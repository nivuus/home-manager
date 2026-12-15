#!/usr/bin/env python3
"""La phase install ne doit JAMAIS detruire une donnee.

Ce hook tourne aussi sur une machine deja installee (`install.py --root /`),
ou config/ porte les automations, la base et les secrets d'une maison entiere.
Chaque assertion ici garde une chose qu'une reinstallation pourrait effacer
sans bruit.

Run: python3 tests/test_install_hook.py
"""
import json
import re
import pathlib
import subprocess
import sys
import tempfile

REPO = pathlib.Path(__file__).resolve().parents[1]
HOOK = REPO / "hooks" / "install.py"
DEST_REL = "opt/nivuus/home-manager"

ANSWERS = {
    "radio_mode": "reseau",
    "slzb_host": "10.0.0.5",
    "thread_port": "6638",
    "zigbee_port": "7638",
    "rcp_baudrate": "460800",
    "thread_device": "/dev/ttyACM0",
    "zigbee_device": "/dev/ttyACM1",
    "thread_txpower": "20",
    "backbone_if": "br0",
    "timezone": "Europe/Paris",
}

failures = []


def check(label, got, want):
    if got != want:
        failures.append(f"{label}: got {got!r}, want {want!r}")


def run(root, answers=None):
    ctx = json.dumps({"answers": answers if answers is not None else ANSWERS})
    return subprocess.run(
        [sys.executable, str(HOOK), "--phase", "install", "--root", str(root)],
        input=ctx, capture_output=True, text=True)


def env_values(path):
    values = {}
    for line in pathlib.Path(path).read_text().splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key, _, value = stripped.partition("=")
            values[key.strip()] = value.strip()
    return values


# --- installation neuve --------------------------------------------------
with tempfile.TemporaryDirectory() as root:
    proc = run(root)
    check("installation neuve reussit", proc.returncode, 0)

    dest = pathlib.Path(root) / DEST_REL
    check("le compose est depose", (dest / "docker-compose.yml").is_file(), True)
    check("la surcouche USB est deposee",
          (dest / "docker-compose.usb.yml").is_file(), True)

    # Le fichier de dev monte des chemins qui n'existent que chez son auteur :
    # le deposer creerait des integrations cassees sur toute autre machine.
    check("le fichier de developpement n'est PAS depose",
          (dest / "docker-compose.dev.yml").exists(), False)

    # Le gabarit a fait son travail ; le laisser a cote du .env rendu ne
    # laisserait pas savoir lequel fait foi.
    check("le gabarit n'est pas laisse sur place",
          (dest / "env.template").exists(), False)

    values = env_values(dest / ".env")
    check("l'hote de la passerelle vient des reponses",
          values["SLZB_HOST"], "10.0.0.5")
    check("l'interface backbone vient des reponses",
          values["BACKBONE_IF"], "br0")
    check("mode reseau : pas de surcouche USB",
          values["COMPOSE_FILE"], "docker-compose.yml")

    # 0600 : le .env porte le mot de passe du broker.
    check("le .env n'est lisible que par root",
          oct((dest / ".env").stat().st_mode & 0o777), "0o600")

    check("le bootstrap de Home Assistant est cree",
          (dest / "config" / "configuration.yaml").is_file(), True)

    # Le bootstrap declare packages: pour que les satellites puissent deposer
    # un fragment de configuration qui sera VRAIMENT charge. Sans cette ligne,
    # config/packages/ existe et Home Assistant l'ignore — un satellite
    # deposerait ses intents dans le vide.
    bootstrap = (dest / "config" / "configuration.yaml").read_text()
    check("le bootstrap charge le repertoire packages/",
          "packages: !include_dir_named packages" in bootstrap, True)

    check("la configuration du broker est deposee",
          (dest / "mosquitto" / "mosquitto.conf").is_file(), True)

    # L'integration personas_home est du CODE, pas de la donnee : elle voyage
    # avec la pile, contrairement au reste de config/.
    personas = dest / "config" / "custom_components" / "personas_home"
    check("l'integration personas_home est deposee",
          (personas / "__init__.py").is_file(), True)
    check("le module de payloads est depose",
          (personas / "payloads.py").is_file(), True)

    # zigbee2mqtt lit son port dans SON fichier, pas dans l'environnement : le
    # bootstrap doit donc porter la reponse du wizard.
    z2m = (dest / "zigbee2mqtt" / "configuration.yaml").read_text()
    check("le bootstrap zigbee2mqtt porte le port repondu",
          "tcp://10.0.0.5:7638" in z2m, True)

    # The frontend can permit joins and push firmware: it must never come up
    # without a token, and the token must be random, private and referenced.
    check("z2m frontend references the secret token",
          "auth_token: '!secret.yaml auth_token'" in z2m, True)
    secret = dest / "zigbee2mqtt" / "secret.yaml"
    check("z2m secret.yaml is created", secret.is_file(), True)
    check("z2m secret.yaml is readable by root only",
          oct(secret.stat().st_mode & 0o777), "0o600")
    first_token = secret.read_text()
    check("z2m token is 64 random hex chars",
          bool(re.fullmatch(r"auth_token: [0-9a-f]{64}\n", first_token)), True)

with tempfile.TemporaryDirectory() as root:
    run(root)
    other = (pathlib.Path(root) / DEST_REL / "zigbee2mqtt" / "secret.yaml").read_text()
    check("two installs get different z2m tokens", other != first_token, True)

# --- mode USB ------------------------------------------------------------
with tempfile.TemporaryDirectory() as root:
    run(root, {**ANSWERS, "radio_mode": "usb"})
    values = env_values(pathlib.Path(root) / DEST_REL / ".env")
    check("mode USB : la surcouche est fusionnee",
          values["COMPOSE_FILE"],
          "docker-compose.yml:docker-compose.usb.yml")

# --- reinstallation sur une production vivante ---------------------------
with tempfile.TemporaryDirectory() as root:
    dest = pathlib.Path(root) / DEST_REL
    (dest / "config").mkdir(parents=True)
    (dest / "mosquitto").mkdir(parents=True)
    (dest / "zigbee2mqtt").mkdir(parents=True)

    # Ce que porte une vraie installation, et qui ne doit pas bouger.
    (dest / "config" / "configuration.yaml").write_text("# 400 automations\n")
    (dest / "config" / "secrets.yaml").write_text("latitude: 48.85\n")
    (dest / "config" / "home-assistant_v2.db").write_text("base sqlite")
    (dest / "mosquitto" / "passwd").write_text("mqtt:$7$hash\n")
    # The owner's frontend token: replacing it would lock the browser out.
    (dest / "zigbee2mqtt" / "secret.yaml").write_text("auth_token: owner-token\n")
    # LE fichier le plus dangereux du lot : il porte network_key et pan_id.
    # L'ecraser ne casse pas zigbee2mqtt, il forme un AUTRE reseau — et les
    # quelques dizaines d'equipements apparies restent sur l'ancien, muets.
    (dest / "zigbee2mqtt" / "configuration.yaml").write_text(
        "advanced:\n  network_key: [1, 2, 3]\n  pan_id: 28047\n")
    (dest / ".env").write_text("TZ=America/Denver\nSLZB_HOST=1.2.3.4\n")

    proc = run(root)
    check("reinstallation reussit", proc.returncode, 0)

    check("configuration.yaml intact",
          (dest / "config" / "configuration.yaml").read_text(),
          "# 400 automations\n")
    check("secrets.yaml intact",
          (dest / "config" / "secrets.yaml").read_text(), "latitude: 48.85\n")
    check("base de donnees intacte",
          (dest / "config" / "home-assistant_v2.db").read_text(), "base sqlite")
    check("comptes du broker intacts",
          (dest / "mosquitto" / "passwd").read_text(), "mqtt:$7$hash\n")
    check("cles du reseau Zigbee intactes",
          (dest / "zigbee2mqtt" / "configuration.yaml").read_text(),
          "advanced:\n  network_key: [1, 2, 3]\n  pan_id: 28047\n")
    check("existing z2m frontend token is kept",
          (dest / "zigbee2mqtt" / "secret.yaml").read_text(),
          "auth_token: owner-token\n")

    values = env_values(dest / ".env")
    check("les valeurs existantes du .env ne sont pas ecrasees",
          values["TZ"], "America/Denver")
    check("les valeurs existantes du .env ne sont pas ecrasees (2)",
          values["SLZB_HOST"], "1.2.3.4")
    check("les variables manquantes sont ajoutees",
          values["BACKBONE_IF"], "br0")

# --- un .env existant nomme encore la surcouche de developpement ---------
# hooks/install.py retire docker-compose.dev.yml du repertoire de deploiement
# a CHAQUE passage (regle 3), meme sur une reinstallation. Si le .env deja en
# place venait d'une version anterieure du hook et nommait encore ce fichier
# dans COMPOSE_FILE, le laisser tel quel rendrait TOUTE commande
# `docker compose` impossible sur la pile — meme celles qui n'ont rien a voir
# avec le developpement, comme `restart homeassistant`.
with tempfile.TemporaryDirectory() as root:
    dest = pathlib.Path(root) / DEST_REL
    (dest / "config").mkdir(parents=True)
    (dest / "mosquitto").mkdir(parents=True)
    (dest / "zigbee2mqtt").mkdir(parents=True)
    (dest / "config" / "configuration.yaml").write_text("# deja installe\n")
    (dest / "mosquitto" / "mosquitto.conf").write_text("# deja installe\n")
    (dest / "zigbee2mqtt" / "configuration.yaml").write_text(
        "advanced:\n  network_key: [1, 2, 3]\n  pan_id: 28047\n")
    (dest / ".env").write_text(
        "TZ=Europe/Paris\n"
        "SLZB_HOST=192.168.0.79\n"
        "COMPOSE_FILE=docker-compose.yml:docker-compose.dev.yml\n")

    proc = run(root)
    check("reinstallation avec surcouche dev referencee reussit",
          proc.returncode, 0)
    check("le fichier de developpement reste absent du deploiement",
          (dest / "docker-compose.dev.yml").exists(), False)

    values = env_values(dest / ".env")
    check("COMPOSE_FILE ne nomme plus la surcouche de developpement absente",
          values["COMPOSE_FILE"], "docker-compose.yml")
    check("les autres valeurs du .env existant restent intactes",
          values["TZ"], "Europe/Paris")
    check("SLZB_HOST du .env existant reste intact",
          values["SLZB_HOST"], "192.168.0.79")

# La meme correction ne doit RIEN faire d'autre : quand COMPOSE_FILE nomme un
# fichier qui est reellement deploye (la surcouche USB), seule DEV_OVERLAY
# est retiree, jamais une autre entree.
with tempfile.TemporaryDirectory() as root:
    dest = pathlib.Path(root) / DEST_REL
    (dest / "config").mkdir(parents=True)
    (dest / "mosquitto").mkdir(parents=True)
    (dest / "zigbee2mqtt").mkdir(parents=True)
    (dest / "config" / "configuration.yaml").write_text("# deja installe\n")
    (dest / "mosquitto" / "mosquitto.conf").write_text("# deja installe\n")
    (dest / "zigbee2mqtt" / "configuration.yaml").write_text(
        "advanced:\n  network_key: [1, 2, 3]\n  pan_id: 28047\n")
    (dest / ".env").write_text(
        "TZ=Europe/Paris\n"
        "COMPOSE_FILE=docker-compose.yml:docker-compose.dev.yml:"
        "docker-compose.usb.yml\n")

    run(root, {**ANSWERS, "radio_mode": "usb"})
    values = env_values(dest / ".env")
    check("seule la surcouche dev est retiree, la surcouche USB reste",
          values["COMPOSE_FILE"],
          "docker-compose.yml:docker-compose.usb.yml")

# --- l'integration est REMPLACEE, pas fusionnee --------------------------
# config/ est protege, mais custom_components/personas_home/ porte le nom de ce
# package : il lui appartient. La copie de stack/ FUSIONNE — un module retire
# entre deux versions, ou un __pycache__ perime, survivrait a la mise a jour et
# Home Assistant le chargerait. C'est la regle 2 de home-stock, apprise la.
#
# Et la reciproque compte autant : les autres repertoires de
# custom_components/ appartiennent a d'autres packages ou au proprietaire de la
# machine. Les emporter serait desinstaller le garde-manger en mettant a jour
# le socle.
with tempfile.TemporaryDirectory() as root:
    dest = pathlib.Path(root) / DEST_REL
    (dest / "config").mkdir(parents=True)
    (dest / "mosquitto").mkdir(parents=True)
    (dest / "zigbee2mqtt").mkdir(parents=True)
    (dest / "config" / "configuration.yaml").write_text("# 400 automations\n")
    (dest / "zigbee2mqtt" / "configuration.yaml").write_text("advanced:\n")

    personas = dest / "config" / "custom_components" / "personas_home"
    (personas / "__pycache__").mkdir(parents=True)
    (personas / "module_retire.py").write_text("# version precedente\n")
    (personas / "__pycache__" / "const.cpython-313.pyc").write_text("perime")

    # Un satellite, depose par un AUTRE package.
    voisin = dest / "config" / "custom_components" / "home_stock"
    voisin.mkdir(parents=True)
    (voisin / "__init__.py").write_text("# appartient a home-stock\n")

    proc = run(root)
    check("mise a jour sur une integration deja presente reussit",
          proc.returncode, 0)

    check("un module retire entre deux versions ne survit pas",
          (personas / "module_retire.py").exists(), False)
    check("un __pycache__ perime ne survit pas",
          (personas / "__pycache__").exists(), False)
    check("l'integration est bien redeposee",
          (personas / "__init__.py").is_file(), True)

    check("l'integration d'un autre package n'est pas emportee",
          (voisin / "__init__.py").read_text(), "# appartient a home-stock\n")

# nivuus_vpn is code this package lays down too: same rule as personas_home.
with tempfile.TemporaryDirectory() as root:
    dest = pathlib.Path(root) / DEST_REL
    vpn = dest / "config" / "custom_components" / "nivuus_vpn"
    (vpn / "__pycache__").mkdir(parents=True)
    (vpn / "removed_module.py").write_text("# previous version\n")
    (dest / "mosquitto").mkdir(parents=True)
    (dest / "zigbee2mqtt").mkdir(parents=True)
    (dest / "zigbee2mqtt" / "configuration.yaml").write_text("advanced:\n")

    proc = run(root)
    check("an update over nivuus_vpn succeeds", proc.returncode, 0)
    check("a module removed from nivuus_vpn does not survive",
          (vpn / "removed_module.py").exists(), False)
    check("a stale nivuus_vpn __pycache__ does not survive",
          (vpn / "__pycache__").exists(), False)
    check("nivuus_vpn is laid down again",
          (vpn / "config_flow.py").is_file(), True)

# nivuus_wizard: same rule. On a host that ran the integration before it was
# versioned, the directory is replaced whole, stale modules included.
with tempfile.TemporaryDirectory() as root:
    dest = pathlib.Path(root) / DEST_REL
    wizard = dest / "config" / "custom_components" / "nivuus_wizard"
    (wizard / "__pycache__").mkdir(parents=True)
    (wizard / "websocket_client.py").write_text("# unversioned predecessor\n")
    (dest / "mosquitto").mkdir(parents=True)
    (dest / "zigbee2mqtt").mkdir(parents=True)
    (dest / "zigbee2mqtt" / "configuration.yaml").write_text("advanced:\n")

    proc = run(root)
    check("an update over nivuus_wizard succeeds", proc.returncode, 0)
    check("a module of the unversioned nivuus_wizard does not survive",
          (wizard / "websocket_client.py").exists(), False)
    check("a stale nivuus_wizard __pycache__ does not survive",
          (wizard / "__pycache__").exists(), False)
    check("nivuus_wizard is laid down with its actions",
          sorted(p.name for p in wizard.iterdir()),
          ["__init__.py", "actions.py", "client.py", "config_flow.py",
           "const.py", "icons.json", "manifest.json", "protocol.py",
           "services.py", "services.yaml", "strings.json", "translations"])

# The sections masonry module under www/ is owned the same way; the rest of
# www/ (HACS cards, uploads) belongs to the machine and must survive.
with tempfile.TemporaryDirectory() as root:
    dest = pathlib.Path(root) / DEST_REL
    masonry = dest / "config" / "www" / "nivuus-sections-masonry"
    masonry.mkdir(parents=True)
    (masonry / "old.js").write_text("// previous version\n")
    community = dest / "config" / "www" / "community" / "card"
    community.mkdir(parents=True)
    (community / "card.js").write_text("// HACS\n")
    (dest / "mosquitto").mkdir(parents=True)
    (dest / "zigbee2mqtt").mkdir(parents=True)
    (dest / "zigbee2mqtt" / "configuration.yaml").write_text("advanced:\n")

    proc = run(root)
    check("an update over nivuus-sections-masonry succeeds",
          proc.returncode, 0)
    check("a file removed from nivuus-sections-masonry does not survive",
          (masonry / "old.js").exists(), False)
    check("nivuus-sections-masonry is laid down",
          (masonry / "nivuus-sections-masonry.js").is_file(), True)
    check("www neighbours of nivuus-sections-masonry survive",
          (community / "card.js").read_text(), "// HACS\n")

# --- un repertoire possede qu'on ne peut pas retirer fait echouer la phase --
# Un lien symbolique (un depot de developpement monte a la main, par exemple)
# ne se retire pas avec rmtree. Avaler cette erreur laissait copytree ecrire A
# TRAVERS le lien, dans un repertoire que ce package ne possede pas.
with tempfile.TemporaryDirectory() as root, \
        tempfile.TemporaryDirectory() as elsewhere:
    dest = pathlib.Path(root) / DEST_REL
    (dest / "config" / "custom_components").mkdir(parents=True)
    (dest / "config" / "custom_components" / "personas_home").symlink_to(
        elsewhere)

    proc = run(root)
    check("un repertoire possede impossible a retirer fait echouer la phase",
          proc.returncode != 0, True)
    check("rien n'est ecrit a travers le lien",
          sorted(p.name for p in pathlib.Path(elsewhere).iterdir()), [])

# --- a link planted at the frontend token stops the phase before any write --
# zigbee2mqtt/ is a data directory a container writes to: a link there would
# have root write the token into a file of the link owner's choosing.
with tempfile.TemporaryDirectory() as root, \
        tempfile.TemporaryDirectory() as elsewhere:
    dest = pathlib.Path(root) / DEST_REL
    (dest / "zigbee2mqtt").mkdir(parents=True)
    target = pathlib.Path(elsewhere) / "target"
    (dest / "zigbee2mqtt" / "secret.yaml").symlink_to(target)

    proc = run(root)
    check("a link at zigbee2mqtt/secret.yaml fails the phase",
          proc.returncode, 1)
    check("nothing is written through the token link", target.exists(), False)
    check("the refusal comes before the first write",
          (dest / ".env").exists(), False)

# --- reponses invalides --------------------------------------------------
with tempfile.TemporaryDirectory() as root:
    # Valider AVANT de deposer le premier octet : un appelant et le package en
    # desaccord sur le contrat est une erreur, pas quelque chose a contourner
    # au milieu d'une copie. Le chemin autonome (config.json ecrit a la main)
    # ne passe par aucun validateur.
    proc = run(root, {**ANSWERS, "radio_mode": "bluetooth"})
    check("un mode radio inconnu est refuse", proc.returncode, 1)
    check("rien n'a ete depose",
          (pathlib.Path(root) / DEST_REL).exists(), False)

if failures:
    print("\n".join(failures))
    sys.exit(1)
print("test_install_hook: OK")
