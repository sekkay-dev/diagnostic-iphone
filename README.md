# Diagnostic iPhone (Windows)

Logiciel gratuit pour les réparateurs et revendeurs : diagnostic d'un iPhone branché au PC, avec l'accord de
son propriétaire (« Se fier à cet ordinateur »).

## Ce qui est vérifié

**Automatiquement :** modèle, version iOS, IMEI, activation, « Localiser mon iPhone », carte SIM, santé et
cycles de la batterie, température, stockage, applications installées, redémarrages forcés (panic).

**Avec l'utilisateur, sur une page ouverte sur l'iPhone (QR code) :** affichage, tactile, caméras, flash,
haut-parleur, micro, boutons, vibreur, Face ID / Touch ID, port de charge.

L'origine des pièces n'est pas vérifiée. La santé de la batterie est une estimation.

## Installation

1. Installez **Appareils Apple** (Microsoft Store) ou **iTunes**.
2. Téléchargez `DiagnosticIPhone.exe` depuis la page *Releases*.
3. L'exécutable n'est pas signé : Windows SmartScreen peut afficher un avertissement.

## Utilisation

1. Branchez l'iPhone et déverrouillez-le.
2. **Diagnostiquer** : acceptez « Se fier » sur l'iPhone. En cas de refus, débranchez, rebranchez et réessayez.
3. **Tests écran / caméras / boutons** : scannez le QR code (iPhone et PC sur le même Wi-Fi).
4. **Exporter le rapport** (HTML).

**Wi-Fi :** l'invitation « Se fier » n'apparaît que par câble. Après un premier appairage,
« Autoriser le Wi-Fi » permet de diagnostiquer sans câble sur le même réseau.

## Confidentialité

Aucune donnée n'est envoyée sur Internet. Le rapport contient l'IMEI et le numéro de série : partagez-le avec
précaution. La page de test est servie en HTTP sur le réseau local, le temps que la fenêtre de test est ouverte ;
utilisez-la sur un réseau de confiance.

## Depuis le code source

Python 3.14 :

```powershell
pip install -r requirements.txt
python app.py
```

Pour construire l'exécutable : `.\build.ps1`

## Licence

GPL-3.0. Utilise [pymobiledevice3](https://github.com/doronz88/pymobiledevice3) (GPL-3.0).
Projet indépendant, non affilié à Apple. iPhone est une marque d'Apple Inc.
