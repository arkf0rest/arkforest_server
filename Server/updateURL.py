import requests
import base64
import json
from dotenv import load_dotenv
import os

# --------------------------
# Configuration GitHub
# --------------------------
load_dotenv()

USERNAME = "arkf0rest"
REPO = "E-univers_alarm"
FILE_PATH = "server.json"
BRANCH = "main"
TOKEN = os.getenv("GITHUB_PAT")

headers = {
    "Authorization": f"token {TOKEN}",
    "Accept": "application/vnd.github+json"
}

# --------------------------
# Fonction pour récupérer l'URL ngrok
# --------------------------
def get_ngrok_url():
    try:
        r = requests.get("http://127.0.0.1:4040/api/tunnels", headers={"Accept": "application/json"})
        r.raise_for_status()
        data = r.json()  # maintenant c’est du JSON
        for tunnel in data["tunnels"]:
            if tunnel["proto"] == "http" or tunnel["proto"] == "https":
                return tunnel["public_url"]
    except Exception as e:
        print("Impossible de récupérer l'URL ngrok :", e)
        return None

# --------------------------
# Fonction pour récupérer le SHA actuel du fichier sur GitHub
# --------------------------
def get_github_sha():
    url = f"https://api.github.com/repos/{USERNAME}/{REPO}/contents/{FILE_PATH}?ref={BRANCH}"
    try:
        res = requests.get(url, headers=headers)
        res.raise_for_status()
        data = res.json()
        return data["sha"]
    except Exception as e:
        print("Impossible de récupérer le SHA GitHub :", e)
        return None

# --------------------------
# Fonction pour mettre à jour server.json sur GitHub
# --------------------------
def update_github_file(new_url):
    sha = get_github_sha()
    if not sha:
        print("Échec : SHA introuvable")
        return

    content_json = json.dumps({"url": new_url})
    content_b64 = base64.b64encode(content_json.encode()).decode()

    payload = {
        "message": f"Mise à jour automatique du serveur : {new_url}",
        "content": content_b64,
        "sha": sha,
        "branch": BRANCH
    }

    update_url = f"https://api.github.com/repos/{USERNAME}/{REPO}/contents/{FILE_PATH}"
    try:
        res = requests.put(update_url, headers=headers, json=payload)
        res.raise_for_status()
        print("✅ server.json mis à jour :", new_url)
    except Exception as e:
        print("Erreur lors de la mise à jour :", e, res.text)

# --------------------------
# Exécution
# --------------------------
ngrok_url = get_ngrok_url()
if ngrok_url:
    update_github_file(ngrok_url)
else:
    print("Aucune URL ngrok disponible")
