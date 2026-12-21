"""Tests écran, caméras, son et boutons : page ouverte sur l'iPhone, résultats renvoyés au PC."""
import json
import secrets
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from engine import BAD, INFO, OK

# (identifiant, groupe, libellé, consigne, outil proposé par la page)
TESTS = (
    ("pixels", "Écran", "Affichage (pixels morts, taches)", "Touchez pour changer de couleur.", "colors"),
    ("touch", "Écran", "Tactile", "Passez le doigt partout. Deux doigts pour quitter.", "touch"),
    ("cam_back", "Caméras", "Caméra arrière", "Prenez une photo et vérifiez la netteté.", "photo_back"),
    ("cam_front", "Caméras", "Caméra avant", "Prenez un selfie et vérifiez la netteté.", "photo_front"),
    ("flash", "Caméras", "Flash / lampe", "Allumez la lampe depuis le centre de contrôle.", None),
    ("speaker", "Son", "Haut-parleur", "Désactivez le mode silencieux, puis lancez le son.", "sound"),
    ("mic", "Son", "Micro", "Filmez en parlant, puis réécoutez.", "video"),
    ("vol_up", "Boutons", "Volume +", "Le volume doit monter.", None),
    ("vol_down", "Boutons", "Volume −", "Le volume doit baisser.", None),
    ("side", "Boutons", "Bouton latéral (allumage)", "Verrouillez puis déverrouillez, et revenez ici.", None),
    ("ring", "Boutons", "Silencieux / bouton Action", "Actionnez-le.", None),
    ("home", "Boutons", "Bouton principal (si présent)", "Appuyez dessus.", None),
    ("vibrate", "Autres", "Vibreur", "Activez puis désactivez le mode silencieux.", None),
    ("biometry", "Autres", "Face ID / Touch ID", "Vérifiez dans Réglages.", None),
    ("charge", "Autres", "Port de charge", "Branchez un chargeur.", None),
)
IDS = {t[0] for t in TESTS}
LABELS = {"ok": ("OK", OK), "bad": ("Défaut", BAD), None: ("Non testé", INFO)}


def sections(results):
    """Sections du rapport ; liste vide si aucun test n'a été fait."""
    if not results:
        return []
    groups = {}
    for key, group, label, *_ in TESTS:
        value, state = LABELS[results.get(key)]
        groups.setdefault(group, []).append((label, value, state, ""))
    return [(f"Test manuel : {group}", rows) for group, rows in groups.items()]


PAGE = r"""<!doctype html><html lang="fr"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>Tests iPhone</title>
<style>
body{font:16px -apple-system,sans-serif;margin:0;padding:12px;background:#f2f2f7;color:#111}
.card{background:#fff;border-radius:12px;padding:12px;margin-bottom:10px}
button,label.btn{font:inherit;border:0;border-radius:8px;padding:10px 14px;margin:6px 6px 0 0;
 background:#e5e5ea;color:#111;display:inline-block}
.ok.on{background:#1a7f37;color:#fff}.bad.on{background:#cf222e;color:#fff}
p{margin:4px 0;color:#59636e}img,video{max-width:100%;margin-top:8px}input[type=file]{display:none}
#full{position:fixed;inset:0;z-index:9;display:none;touch-action:none}
.cell{position:absolute;box-sizing:border-box;border:1px solid #999;background:#fff}
.cell.hit{background:#1a7f37}
</style>
<h2>Tests iPhone</h2><div id="list"></div><p id="net"></p><div id="full"></div>
<script>
const TESTS = __TESTS__;
const full = document.getElementById('full'), marks = {};

function send(id, value) {
  marks[id].forEach(b => b.classList.toggle('on', b.dataset.v === value));
  fetch(location.pathname + '/result', {method: 'POST', body: JSON.stringify({id, value})})
    .then(r => { if (!r.ok) throw 0; document.getElementById('net').textContent = ''; })
    .catch(() => { document.getElementById('net').textContent = 'PC injoignable : résultat non envoyé.'; });
}
function close() { full.style.display = 'none'; full.innerHTML = ''; full.ontouchstart = full.ontouchmove = full.onclick = null; }
function colors() {
  const list = ['#fff', '#000', '#f00', '#0f0', '#00f']; let i = 0;
  full.style.cssText = 'display:block;background:' + list[0];
  full.onclick = () => { if (++i === list.length) close(); else full.style.background = list[i]; };
}
function touch() {
  full.style.cssText = 'display:block;background:#fff';
  const cols = 6, rows = 12; let left = cols * rows;
  for (let y = 0; y < rows; y++) for (let x = 0; x < cols; x++) {
    const c = document.createElement('div'); c.className = 'cell';
    c.style.cssText = `left:${x * 100 / cols}%;top:${y * 100 / rows}%;width:${100 / cols}%;height:${100 / rows}%`;
    full.appendChild(c);
  }
  full.ontouchstart = full.ontouchmove = e => {
    e.preventDefault();
    if (e.touches.length > 1) return close();
    const el = document.elementFromPoint(e.touches[0].clientX, e.touches[0].clientY);
    if (el && el.classList.contains('cell') && !el.classList.contains('hit')) {
      el.classList.add('hit');
      if (--left === 0) { close(); send('touch', 'ok'); }
    }
  };
}
function sound() {
  const ctx = new (window.AudioContext || window.webkitAudioContext)();
  const osc = ctx.createOscillator(), gain = ctx.createGain();
  osc.connect(gain); gain.connect(ctx.destination); gain.gain.value = 0.4;
  osc.frequency.setValueAtTime(200, ctx.currentTime);
  osc.frequency.linearRampToValueAtTime(3000, ctx.currentTime + 3);
  osc.start(); osc.stop(ctx.currentTime + 3); osc.onended = () => ctx.close();
}
function capture(box, type, facing, text) {
  const label = document.createElement('label'); label.className = 'btn'; label.textContent = text;
  const input = document.createElement('input'); input.type = 'file'; input.accept = type + '/*';
  input.setAttribute('capture', facing);
  const view = document.createElement(type === 'image' ? 'img' : 'video');
  view.controls = true; view.setAttribute('playsinline', ''); view.hidden = true;
  input.onchange = () => { if (input.files[0]) { view.src = URL.createObjectURL(input.files[0]); view.hidden = false; } };
  label.appendChild(input); box.append(label, view);
}
for (const [id, group, name, hint, tool] of TESTS) {
  const card = document.createElement('div'); card.className = 'card';
  card.innerHTML = `<b>${name}</b><p>${hint}</p>`;
  const tools = document.createElement('div'); card.appendChild(tools);
  const action = {colors: ['Lancer', colors], touch: ['Lancer', touch], sound: ['Jouer le son', sound]}[tool];
  if (action) { const b = document.createElement('button'); b.textContent = action[0]; b.onclick = action[1]; tools.appendChild(b); }
  if (tool === 'photo_back') capture(tools, 'image', 'environment', 'Prendre une photo');
  if (tool === 'photo_front') capture(tools, 'image', 'user', 'Prendre un selfie');
  if (tool === 'video') capture(tools, 'video', 'user', 'Filmer');
  marks[id] = [['ok', 'OK'], ['bad', 'Défaut']].map(([v, t]) => {
    const b = document.createElement('button'); b.className = v; b.dataset.v = v; b.textContent = t;
    b.onclick = () => send(id, v); card.appendChild(b); return b;
  });
  document.getElementById('list').appendChild(card);
}
</script></html>"""


def lan_ip():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("10.255.255.255", 1))  # aucun paquet envoyé : choisit l'interface
            return probe.getsockname()[0]
        except OSError:
            return "127.0.0.1"


class TestServer:
    """Sert la page sur le réseau local ; l'adresse contient un jeton aléatoire."""

    def __init__(self, on_result, host="0.0.0.0"):
        token = secrets.token_urlsafe(8)
        tests = json.dumps([list(t) for t in TESTS], ensure_ascii=False)
        page = PAGE.replace("__TESTS__", tests).encode()

        class Handler(BaseHTTPRequestHandler):
            timeout = 10

            def reply(self, code, body=b""):
                self.send_response(code)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == f"/{token}":
                    self.reply(200, page)
                else:
                    self.reply(404)

            def do_POST(self):
                if self.path != f"/{token}/result":
                    return self.reply(404)
                try:
                    size = int(self.headers.get("Content-Length", 0))
                    if not 0 < size <= 200:
                        raise ValueError
                    data = json.loads(self.rfile.read(size))
                    key, value = data["id"], data["value"]
                    if key not in IDS or value not in ("ok", "bad"):
                        raise ValueError
                except (ValueError, KeyError, TypeError):
                    return self.reply(400)
                on_result(key, value)
                self.reply(200)

            def log_message(self, *args):  # pas de console dans l'exécutable
                pass

        self.httpd = ThreadingHTTPServer((host, 0), Handler)
        self.httpd.daemon_threads = True
        address = lan_ip() if host == "0.0.0.0" else host
        self.url = f"http://{address}:{self.httpd.server_address[1]}/{token}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
