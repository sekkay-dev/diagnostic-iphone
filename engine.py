"""Moteur : détection, appairage (« Se fier à cet ordinateur ») et diagnostic iPhone."""
import asyncio
import json
import re
from datetime import datetime

from pymobiledevice3 import usbmux
from pymobiledevice3.exceptions import (
    PairingDialogResponsePendingError,
    PasswordRequiredError,
    UserDeniedPairingError,
)
from pymobiledevice3.lockdown import create_using_usbmux, get_mobdev2_lockdowns
from pymobiledevice3.services.crash_reports import CrashReportsManager
from pymobiledevice3.services.diagnostics import DiagnosticsService
from pymobiledevice3.services.installation_proxy import InstallationProxyService

OK, WARN, BAD, INFO = "ok", "warn", "bad", "info"
PAIR_TIMEOUT = 60


class TrustError(Exception):
    """L'appairage n'a pas abouti ; le message est affichable tel quel."""


async def discover(wifi=True):
    """Retourne {udid: {"name", "link"}} pour les iPhone visibles (USB puis Wi-Fi)."""
    found = {}
    for dev in await usbmux.list_devices():
        link = "USB" if dev.connection_type == "USB" else "Wi-Fi"
        if dev.serial in found and link != "USB":
            continue
        entry = {"name": dev.serial, "link": link}
        try:
            client = await asyncio.wait_for(
                create_using_usbmux(dev.serial, autopair=False, connection_type=dev.connection_type), 8)
            try:
                entry["name"] = client.all_values.get("DeviceName") or dev.serial
                entry["paired"] = client.paired
            finally:
                await client.close()
        except Exception:
            pass
        found[dev.serial] = entry
    if wifi:
        # Seuls les iPhone déjà appairés par câble sont joignables par le réseau.
        try:
            async for _, client in get_mobdev2_lockdowns(only_paired=True, timeout=2):
                try:
                    found.setdefault(client.udid, {
                        "name": client.all_values.get("DeviceName") or client.udid,
                        "link": "Wi-Fi", "paired": True})
                finally:
                    await client.close()
        except Exception:
            pass
    return found


async def connect(udid, link):
    """Ouvre une session de confiance, en envoyant l'invitation si nécessaire."""
    if link == "Wi-Fi":
        async for _, client in get_mobdev2_lockdowns(udid=udid, only_paired=True, timeout=5):
            return client
        # Wi-Fi vu par le service Apple plutôt que par Bonjour
    client = await create_using_usbmux(udid, autopair=False)
    if client.paired:
        return client
    try:
        await client.pair(timeout=PAIR_TIMEOUT)
        await client.validate_pairing()
    except UserDeniedPairingError:
        await client.close()
        raise TrustError("L'utilisateur a appuyé sur « Ne pas se fier ».\n"
                         "Débranchez puis rebranchez le câble avant de renvoyer l'invitation.")
    except PasswordRequiredError:
        await client.close()
        raise TrustError("L'iPhone est verrouillé. Déverrouillez-le puis renvoyez l'invitation.")
    except PairingDialogResponsePendingError:
        await client.close()
        raise TrustError(f"Aucune réponse après {PAIR_TIMEOUT} secondes.")
    except BaseException:
        await client.close()
        raise
    if not client.paired:
        await client.close()
        raise TrustError("L'appairage n'a pas été confirmé. Renvoyez l'invitation.")
    return client


def go(n):
    return f"{n / 1e9:.1f} Go"


def battery_rows(bat, rows):
    data = bat.get("BatteryData") or {}
    design = bat.get("DesignCapacity") or data.get("DesignCapacity")
    full = bat.get("NominalChargeCapacity") or bat.get("AppleRawMaxCapacity")
    cycles = bat.get("CycleCount", data.get("CycleCount"))
    temp = bat.get("Temperature")
    if design and full and design > 200:
        health = min(100, round(full * 100 / design))
        state = OK if health >= 85 else WARN if health >= 80 else BAD
        note = "" if state == OK else "à surveiller" if state == WARN else "batterie à remplacer"
        rows.append(("Santé (estimation)", f"{health} %", state, note))
        rows.append(("Capacité actuelle / d'origine", f"{full} / {design} mAh", INFO, ""))
    if cycles is not None:
        rows.append(("Cycles de charge", str(cycles), OK if cycles < 500 else WARN, ""))
    if temp is not None:
        c = temp / 100
        rows.append(("Température", f"{c:.1f} °C", OK if c < 38 else WARN if c < 45 else BAD, ""))
    if "CurrentCapacity" in bat:
        rows.append(("Charge", f"{bat['CurrentCapacity']} %", INFO, ""))
    if "IsCharging" in bat:
        rows.append(("En charge", "oui" if bat["IsCharging"] else "non", INFO, ""))


PANIC_HINTS = (
    (r"missing sensor", "capteur manquant : nappe de charge, proximité ou batterie à vérifier"),
    (r"thermalmonitord", "surveillance thermique : souvent un capteur ou une nappe défectueuse"),
    (r"\bi2c", "bus I2C : périphérique ou nappe défectueuse"),
    (r"\bAOP\b", "coprocesseur capteurs (AOP)"),
    (r"\bSMC\b", "contrôleur d'alimentation (SMC)"),
    (r"\bANS2?\b|nand", "stockage (NAND)"),
    (r"\bSEP\b", "Secure Enclave"),
    (r"watchdog", "blocage système (watchdog)"),
)


def panic_hint(text):
    match = re.search(r'"panicString"\s*:\s*"((?:[^"\\]|\\.)*)"', text)
    body = match.group(1) if match else text[:4000]
    for pattern, hint in PANIC_HINTS:
        if re.search(pattern, body, re.I):
            return hint
    return "cause à analyser dans le fichier"


async def diagnose(client, progress=lambda msg: None):
    """Retourne une liste de sections (titre, [(libellé, valeur, état, remarque)])."""
    sections = []

    async def section(title, filler):
        progress(f"Analyse : {title}…")
        rows = []
        try:
            await asyncio.wait_for(filler(rows), 90)
        except Exception as e:
            rows.append(("Lecture impossible", type(e).__name__, INFO, str(e)[:200]))
        sections.append((title, rows))

    values = client.all_values

    async def identity(rows):
        for label, key in (("Nom", "DeviceName"), ("Modèle", "ProductType"), ("Référence", "ModelNumber"),
                           ("Région", "RegionInfo"), ("Version iOS", "ProductVersion"),
                           ("Build", "BuildVersion"), ("Numéro de série", "SerialNumber"),
                           ("IMEI", "InternationalMobileEquipmentIdentity"),
                           ("IMEI 2", "InternationalMobileEquipmentIdentity2"),
                           ("Processeur", "HardwarePlatform"), ("UDID", "UniqueDeviceID"),
                           ("Baseband", "BasebandVersion")):
            if values.get(key):
                rows.append((label, str(values[key]), INFO, ""))

    async def security(rows):
        state = values.get("ActivationState")
        rows.append(("Activation", str(state), OK if state == "Activated" else BAD, ""))
        try:
            locate = await client.get_value("com.apple.fmip", "IsAssociated")
        except Exception:
            locate = None
        if isinstance(locate, bool):
            rows.append(("Localiser mon iPhone", "activé" if locate else "désactivé",
                         WARN if locate else OK,
                         "à désactiver avant revente" if locate else ""))
        if "PasswordProtected" in values:
            rows.append(("Code de verrouillage", "oui" if values["PasswordProtected"] else "non", INFO, ""))
        sim = values.get("SIMStatus")
        if sim:
            ready = sim == "kCTSIMSupportSIMStatusReady"
            rows.append(("Carte SIM", "prête" if ready else sim.replace("kCTSIMSupportSIMStatus", ""),
                         OK if ready else WARN, ""))

    async def battery(rows):
        async with DiagnosticsService(client) as diag:
            bat = await diag.get_battery()
        if not bat:
            raise RuntimeError("aucune donnée batterie")
        battery_rows(bat, rows)

    async def storage(rows):
        disk = await client.get_value("com.apple.disk_usage")
        total = disk.get("TotalDiskCapacity")
        free = disk.get("AmountDataAvailable") or disk.get("TotalDataAvailable")
        if total:
            rows.append(("Capacité totale", go(total), INFO, ""))
        if total and free is not None:
            pct = free * 100 / total
            state = OK if pct >= 10 else WARN if pct >= 5 else BAD
            rows.append(("Espace libre", f"{go(free)} ({pct:.0f} %)", state,
                         "" if state == OK else "stockage presque plein"))

    async def apps(rows):
        async with InstallationProxyService(client) as proxy:
            found = await proxy.get_apps(application_type="User")
        rows.append(("Applications installées", str(len(found)), INFO, ""))

    async def crashes(rows):
        async with CrashReportsManager(client) as manager:
            files = await manager.ls("/", depth=-1)
            panics = sorted((f for f in files if "panic" in f.rsplit("/", 1)[-1].lower()
                             and f.endswith((".ips", ".log"))),
                            key=lambda f: re.findall(r"\d{4}-\d\d-\d\d-\d+", f)[-1:])
            reports = [f for f in files if f.endswith((".ips", ".crash"))]
            rows.append(("Rapports de plantage", str(len(reports)), INFO, ""))
            rows.append(("Redémarrages forcés (panic)", str(len(panics)),
                         OK if not panics else WARN if len(panics) < 3 else BAD, ""))
            for path in panics[-5:]:
                raw = await manager.afc.get_file_contents(path)
                text = raw.decode("utf-8", "replace")
                rows.append((path.rsplit("/", 1)[-1], panic_hint(text), WARN, ""))

    await section("Identité", identity)
    await section("Sécurité et réseau", security)
    await section("Batterie", battery)
    await section("Stockage", storage)
    await section("Applications", apps)
    await section("Plantages", crashes)
    return sections


async def enable_wifi(client):
    await client.set_enable_wifi_connections(True)


def verdict(sections):
    rows = [r for _, rs in sections for r in rs]
    bad = sum(r[2] == BAD for r in rows)
    warn = sum(r[2] == WARN for r in rows)
    if bad:
        return BAD, f"{bad} problème(s), {warn} avertissement(s)"
    if warn:
        return WARN, f"{warn} avertissement(s)"
    if any(r[0] == "Lecture impossible" for r in rows):
        return WARN, "Diagnostic incomplet"
    return OK, "Aucun problème détecté par les tests"


def html_report(sections):
    from html import escape
    colors = {OK: "#1a7f37", WARN: "#9a6700", BAD: "#cf222e", INFO: "#1f2328"}
    state, summary = verdict(sections)
    out = ["<!doctype html><html lang='fr'><meta charset='utf-8'><title>Diagnostic iPhone</title>",
           "<style>body{font:14px Segoe UI,Arial;max-width:760px;margin:32px auto;color:#1f2328}"
           "table{width:100%;border-collapse:collapse}td{border-bottom:1px solid #ddd;padding:5px;"
           "vertical-align:top;overflow-wrap:anywhere}td:first-child{width:38%;color:#59636e}</style>",
           f"<h1>Diagnostic iPhone</h1><p>{datetime.now():%d/%m/%Y %H:%M}</p>",
           f"<h2 style='color:{colors[state]}'>{escape(summary)}</h2>"]
    for title, rows in sections:
        out.append(f"<h3>{escape(title)}</h3><table>")
        for label, value, st, note in rows:
            out.append(f"<tr><td>{escape(label)}</td><td style='color:{colors[st]}'>{escape(value)}</td>"
                       f"<td>{escape(note)}</td></tr>")
        out.append("</table>")
    out.append("<p><small>Les tests manuels reposent sur l'appréciation du technicien. "
               "L'origine des pièces n'est pas vérifiée.</small></p></html>")
    return "".join(out)
