import asyncio
import threading
from flask import Flask, request, jsonify
import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv
import os
import jwt
import datetime
from flask_cors import CORS
import yt_dlp
import logging
from logging.handlers import RotatingFileHandler
import csv
from datetime import datetime, timedelta
from googleapiclient.discovery import build
from google.oauth2.service_account import Credentials


load_dotenv()

# Fonction générer un token d'identification
SECRET_KEY = os.getenv("SECRET_KEY")

def generate_extension_token():
    payload = {
        "extension": "E-univers_alarm",
        "exp": datetime.utcnow() + timedelta(hours=1)
    }
    token = jwt.encode(payload, SECRET_KEY, algorithm="HS256")
    return token

# ---- Flask ----
app = Flask(__name__)

allowedMessages = {
    "⚠️ Une attaque est en cours.",
    "Toutes les expéditions sont rentrées."
}

# ---- Logging ----
logger = logging.getLogger("my_server_logger")
logger.setLevel(logging.INFO)

handler = RotatingFileHandler("logs/server.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
formatter = logging.Formatter("%(asctime)s | %(levelname)s | %(message)s")
handler.setFormatter(formatter)
logger.addHandler(handler)

def log_request(route, discord_id=None, token_valid=None, message=None, fleet=None, attaquants=None, level="info"):
    parts = [route]
    if discord_id: parts.append(f"discord_id={discord_id}")
    if token_valid is not None: parts.append(f"token={'VALID' if token_valid else 'INVALID'}")
    if message: parts.append(f"message={message}")
    if fleet is not None: parts.append(f"fleet={fleet}")
    if attaquants is not None: parts.append(f"attaquants={attaquants}")

    log_msg = " | ".join(parts)

    if level == "info":
        logger.info(log_msg)
    elif level == "warning":
        logger.warning(log_msg)
    elif level == "error":
        logger.error(log_msg)

# ------------------- Variables Google -------------------
SCOPES = ['https://www.googleapis.com/auth/spreadsheets']
SERVICE_ACCOUNT_FILE = "service_account.json"
SPREADSHEET_ID = os.getenv("SPREADSHEET_ID")
SHEET_NAME = os.getenv("SHEET_NAME", "Map")
BASE_PATH = os.getenv("BASE_PATH", "data")
os.makedirs(BASE_PATH, exist_ok=True)


# ------------------- Fonctions -------------------
def generate_csv_from_data(players_data, csv_path):
    players = sorted(players_data.keys(), key=str.casefold)
    max_planets = max(len(players_data[p]["planets"]) for p in players)

    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, delimiter=";")
        writer.writerow(players)
        writer.writerow([", ".join(players_data[p]["badges"]) if players_data[p]["badges"] else "" for p in players])
        for i in range(max_planets):
            row = [players_data[p]["planets"][i] if i < len(players_data[p]["planets"]) else "" for p in players]
            writer.writerow(row)


def update_google_sheet(csv_path):
    # Auth Service Account (ZÉRO OAuth)
    creds = Credentials.from_service_account_file(
        SERVICE_ACCOUNT_FILE,
        scopes=SCOPES
    )

    # Lire CSV
    values = []
    with open(csv_path, "r", encoding="utf-8") as f:
        reader = csv.reader(f, delimiter=";")
        for row in reader:
            values.append(row)

    service = build("sheets", "v4", credentials=creds)
    sheet = service.spreadsheets()

    spreadsheet = sheet.get(spreadsheetId=SPREADSHEET_ID).execute()
    sheets = spreadsheet.get("sheets", [])
    sheet_id = next(
        (s["properties"]["sheetId"] for s in sheets if s["properties"]["title"] == SHEET_NAME),
        None
    )

    if sheet_id is None:
        raise ValueError(f"Feuille '{SHEET_NAME}' introuvable.")

    # Vider la feuille
    sheet.batchUpdate(
        spreadsheetId=SPREADSHEET_ID,
        body={
            "requests": [{
                "updateCells": {
                    "range": {"sheetId": sheet_id},
                    "fields": "userEnteredValue"
                }
            }]
        }
    ).execute()

    # Écrire les nouvelles valeurs
    sheet.values().update(
        spreadsheetId=SPREADSHEET_ID,
        range=SHEET_NAME,
        valueInputOption="RAW",
        body={"values": values}
    ).execute()

    # Centrer le texte
    sheet.batchUpdate(
        spreadsheetId=SPREADSHEET_ID,
        body={
            "requests": [{
                "repeatCell": {
                    "range": {"sheetId": sheet_id},
                    "cell": {
                        "userEnteredFormat": {
                            "horizontalAlignment": "CENTER",
                            "verticalAlignment": "MIDDLE"
                        }
                    },
                    "fields": "userEnteredFormat(horizontalAlignment,verticalAlignment)"
                }
            }]
        }
    ).execute()



def process_galaxy_data(players_data):
    csv_path = os.path.join(BASE_PATH, f"galaxy_{datetime.now().strftime('%Y-%m-%d_%H-%M')}.csv")
    generate_csv_from_data(players_data, csv_path)
    print(f"CSV généré : {csv_path}")
    update_google_sheet(csv_path)
    print("Google Sheet mise à jour ✅")

# ---- Discord Bot ----
TOKEN = os.getenv("DISCORD_TOKEN")
CHANNEL_ID = int(os.getenv("CHANNEL_ID"))


intents = discord.Intents.default()
intents.messages = True
intents.message_content = True
intents.members = True

# Queue par serveur
queues = {}

# Créer le dossier temporaire pour la musique
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TEMP_DIR = os.path.join(BASE_DIR, "audio_temp")
os.makedirs(TEMP_DIR, exist_ok=True)

bot = commands.Bot(command_prefix="!", intents=intents)  # garde le préfixe mais on utilisera tree pour les slash

# Sync des slash commands au démarrage
@bot.event
async def on_ready():
    print(f"✅ Bot connecté : {bot.user}")
    try:
        synced = await bot.tree.sync()
        print(f"{len(synced)} commandes slash synchronisées.")
    except Exception as e:
        print(f"Erreur lors de la synchronisation : {e}")



# ---- Command clear ----
@bot.tree.command(
    name="clear",
    description="Supprime des messages du salon"
)
@app_commands.describe(amount="Nombre de messages à supprimer (max 100)")
@app_commands.checks.has_permissions(manage_messages=True)
async def clear(interaction: discord.Interaction, amount: int = 100):
    await interaction.response.defer(ephemeral=True)

    channel = interaction.channel
    if not isinstance(channel, discord.TextChannel):
        await interaction.followup.send(
            "❌ Cette commande doit être utilisée dans un salon texte.",
            ephemeral=True
        )
        return

    try:
        deleted = await channel.purge(limit=amount)
        await interaction.followup.send(
            f"🧹 {len(deleted)} messages supprimés.",
            ephemeral=True
        )
    except discord.Forbidden:
        await interaction.followup.send(
            "❌ Je n'ai pas la permission de supprimer les messages.",
            ephemeral=True
        )
    except discord.HTTPException as e:
        await interaction.followup.send(
            f"⚠️ Erreur Discord : {e}",
            ephemeral=True
        )

@clear.error
async def clear_error(interaction: discord.Interaction, error):
    if isinstance(error, app_commands.MissingPermissions):
        await interaction.response.send_message(
            "❌ Vous n'avez pas la permission de gérer les messages.", ephemeral=True
        )

# ---- Command info ----
@bot.tree.command(
    name="info",
    description="Donne des infos sur un utilisateur via son ID"
)
@app_commands.describe(user_id="ID Discord de l'utilisateur")
async def info(interaction: discord.Interaction, user_id: str):
    await interaction.response.defer(ephemeral=False)

    try:
        user_id_int = int(user_id)
        user = await bot.fetch_user(user_id_int)
    except ValueError:
        await interaction.followup.send("❌ L'ID doit être un nombre.", ephemeral=True)
        return
    except discord.NotFound:
        await interaction.followup.send("❌ Utilisateur introuvable.", ephemeral=True)
        return
    except discord.HTTPException as e:
        await interaction.followup.send(f"⚠️ Erreur Discord : {e}", ephemeral=True)
        return

    creation = discord.utils.snowflake_time(user.id)
    avatar = user.avatar.url if user.avatar else None

    embed = discord.Embed(
        title=f"Infos de {user.name}",
        color=discord.Color.blue()
    )
    embed.set_thumbnail(url=avatar)
    embed.add_field(name="Name", value=user.name, inline=True)
    embed.add_field(name="Bot ?", value=str(user.bot), inline=True)
    embed.add_field(name="ID", value=user.id, inline=False)
    embed.add_field(name="Date de création du compte", value=creation.strftime("%d/%m/%Y %H:%M:%S"), inline=False)

    await interaction.followup.send(embed=embed, ephemeral=False)


# ---- Command join ----

@bot.tree.command(
    name="join",
    description="Fais rejoindre le salon vocal"
)
async def join(interaction: discord.Interaction):
    if interaction.user.voice:
        await interaction.user.voice.channel.connect()
        await interaction.response.send_message(f"Connecté à {interaction.user.voice.channel.name}")
    else:
        await interaction.response.send_message("Vous devez être dans un salon vocal", ephemeral=True)


# ---- Command leave ----

@bot.tree.command(
    name="leave",
    description="Fait quitter le bot"
)
async def leave(interaction: discord.Interaction):
    if interaction.guild.voice_client:
        await interaction.guild.voice_client.disconnect()
        await interaction.response.send_message("Déconnecté")
    else:
        await interaction.response.send_message("Le bot n'est pas connecté", ephemeral=True)


# ---- Command play ----
@bot.tree.command(
    name="play",
    description="Jouer une musique YouTube ou une playlist"
)
@app_commands.describe(url="Lien Youtube")
async def play(interaction: discord.Interaction, url: str):
    if not interaction.user.voice:
        await interaction.response.send_message("Vous devez être dans un salon vocal", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=False)
    guild_id = interaction.guild.id

    # Se connecter au salon vocal si nécessaire
    vc = interaction.guild.voice_client
    if not vc:
        vc = await interaction.user.voice.channel.connect()

    # Créer la queue si elle n'existe pas
    queues.setdefault(guild_id, [])

    filename_template = os.path.join(TEMP_DIR, "%(id)s.%(ext)s")
    ydl_opts = {
        'format': 'bestaudio/best',
        'quiet': True,
        'ignoreerrors': True,
        'no_warnings': True,
        'outtmpl': filename_template,
        'noplaylist': False,
        'cookiefile': 'www.youtube.com_cookies.txt',
    }

    # Télécharger info (sans doublons)
    try:
        info = await asyncio.to_thread(lambda: yt_dlp.YoutubeDL(ydl_opts).extract_info(url, download=True))
    except Exception as e:
        await interaction.followup.send(f"❌ Erreur lors du téléchargement : {e}", ephemeral=True)
        return

    if 'entries' in info:
        videos = info['entries']
    else:
        videos = [info]

    added_tracks = []

    for video in videos:
        if not video:
            continue
        file_path = os.path.join(TEMP_DIR, f"{video['id']}.{video['ext']}")
        queues[guild_id].append({
            "file": file_path,
            "title": video["title"],
            "thumbnail": video.get("thumbnail")
        })
        added_tracks.append(video["title"])

    # Fonction de lecture
    def play_next():
        if not queues[guild_id]:
            return
        current = queues[guild_id][0]
        current_file = current["file"]

        def after_playing(error):
            queues[guild_id].pop(0)

            async def remove_file_later():
                await asyncio.sleep(60)
                if os.path.exists(current_file):
                    os.remove(current_file)
            asyncio.run_coroutine_threadsafe(remove_file_later(), bot.loop)

            if queues[guild_id]:
                next_vc = bot.get_guild(guild_id).voice_client
                if next_vc:
                    play_next()

        if vc.is_playing():
            vc.stop()

        vc.play(
            discord.FFmpegPCMAudio(
                current_file,
                executable="ffmpeg",
                options="-vn -ar 48000 -ac 2 -b:a 192k"
            ),
            after=after_playing
        )

    if not vc.is_playing():
        play_next()

    # Embed d'information
    description = "\n".join(added_tracks[:10])
    if len(added_tracks) > 10:
        description += f"\n...et {len(added_tracks)-10} autres"

    embed = discord.Embed(
        title=f"🎵 {len(added_tracks)} musique(s) ajoutée(s) à la queue",
        description=description,
        color=discord.Color.blurple()
    )

    if queues[guild_id][0].get("thumbnail"):
        embed.set_thumbnail(url=queues[guild_id][0]["thumbnail"])

    await interaction.followup.send(embed=embed)


# ---- Command queue ----
@bot.tree.command(
    name="queue",
    description="Voir la liste des musiques"
)
async def queue_list(interaction: discord.Interaction):
    guild_id = interaction.guild.id
    await interaction.response.defer(ephemeral=False)

    if guild_id not in queues or not queues[guild_id]:
        await interaction.followup.send("🎵 Queue vide.")
        return

    queue = queues[guild_id]
    max_fields = 25  # Discord limite à 25 champs
    description = ""

    for i, track in enumerate(queue[:max_fields]):
        next_title = queue[i+1]['title'] if i+1 < len(queue) else "Fin de la queue"
        description += f"**{i+1}. {track['title']}** → {next_title}\n"

    if len(queue) > max_fields:
        description += f"\n...et {len(queue) - max_fields} autres musiques"

    embed = discord.Embed(
        title=f"🎶 Queue de lecture ({len(queue)} musiques)",
        description=description,
        color=discord.Color.green()
    )

    if queue[0].get("thumbnail"):
        embed.set_thumbnail(url=queue[0]["thumbnail"])

    await interaction.followup.send(embed=embed)



# ---- Command nowplaying ----

@bot.tree.command(
    name="nowplaying",
    description="Musique en cours"
)
async def now_playing(interaction: discord.Interaction):
    guild_id = interaction.guild.id
    vc = interaction.guild.voice_client

    if not vc or not vc.is_playing() or guild_id not in queues or not queues[guild_id]:
        await interaction.response.send_message("❌ Aucune musique en cours", ephemeral=True)
        return

    current = queues[guild_id][0]
    embed = discord.Embed(
        title="🎵 Musique en cours",
        description=current["title"],
        color=discord.Color.blurple()
    )
    if current.get("thumbnail"):
        embed.set_thumbnail(url=current["thumbnail"])

    await interaction.response.send_message(embed=embed)


# ---- Command skip ----

@bot.tree.command(
    name="skip",
    description="Passer la musique"
)
async def skip(interaction: discord.Interaction):
    guild_id = interaction.guild.id
    vc = interaction.guild.voice_client
    await interaction.response.defer(ephemeral=False)

    if not vc or not vc.is_playing() or guild_id not in queues or not queues[guild_id]:
        await interaction.followup.send("❌ Rien à passer")
        return

    vc.stop()
    await interaction.followup.send("⏭ Musique passée !")



# ---- Endpoint Flask ----
@app.route("/notify", methods=["POST"])
def notify():
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        log_request("/notify", level="warning")
        return "Unauthorized", 401

    token = auth_header.replace("Bearer ", "")
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=["HS256"])
        if payload.get("extension") != "E-univers_alarm":
            log_request("/notify", level="warning")
            return "Forbidden", 403
    except jwt.ExpiredSignatureError:
        log_request("/notify", level="warning")
        return "Token expired", 401
    except Exception:
        log_request("/notify", level="warning")
        return "Invalid token", 403

    data = request.json or {}
    message = data.get("message")
    discord_id = data.get("discord_id")

    # fleet, attaquants, arrivalTime, targetCoords sont OPTIONNELS
    fleet = data.get("fleet") if isinstance(data.get("fleet"), list) else []
    attaquants = data.get("attaquants") if isinstance(data.get("attaquants"), list) else []
    arrivalTime = data.get("arrivalTime") if isinstance(data.get("arrivalTime"), list) else []
    targetCoords = data.get("targetCoords") if isinstance(data.get("targetCoords"), list) else []

    if not message or not discord_id:
        log_request("/notify", level="warning")
        return "Bad request", 400
    
    if message not in allowedMessages:
        log_request("/notify", discord_id=discord_id, message=message, level="warning")
        return "Bad Request", 400

    try:
        discord_id = int(discord_id)
    except ValueError:
        log_request("/notify", discord_id=discord_id, level="warning")
        return "Invalid discord_id", 400

    # Log principal de la requête valide
    log_request("/notify", discord_id=discord_id, token_valid=True, message=message, fleet=fleet)

    # Mapping ID → nom de vaisseau
    VESSELS = {
        41: "Petit Transporteur",
        42: "Grand Transporteur",
        43: "Chasseur Léger",
        44: "Chasseur Lourd",
        45: "Croiseur",
        46: "Vaisseau de Bataille",
        47: "Recycleur",
        48: "Sonde d'espionnage",
        49: "Satelite Solaire",
        50: "Colonisateur",
        51: "Bombardier",
        52: "Destructeur",
        53: "Extracteur",
        54: "Fossoyeur",
        55: "Etoile de la mort",
        56: "Traqueur"
    }

    # Normalisation de la flotte
    fleet_normalized = [
        {
            "id": v.get("id"),
            "nombre": v.get("nombre", 0),
            "nom": VESSELS.get(v.get("id"), "Inconnu")
        }
        for v in fleet
        if isinstance(v, dict) and "id" in v
    ]

    # Préparer les chaînes pour Discord
    fleet_str = "\n".join([f"{v['nom']} x {v['nombre']}" for v in fleet_normalized]) or None
    attaquants_str = ", ".join([f"<@{uid}>" for uid in attaquants]) or None
    arrival_str = ", ".join(arrivalTime) if arrivalTime else None
    coords_str = ", ".join(targetCoords) if targetCoords else None

    async def send_dynamic_embed():
        try:
            channel = bot.get_channel(CHANNEL_ID)
            user = await bot.fetch_user(discord_id)

            # --- Embed public ---
            embed_channel = discord.Embed(
                title=message,
                color=discord.Color.red() if "attaque" in message.lower() else discord.Color.green()
            )

            # --- Infos utilisateur si dispo ---
            if user:
                creation = discord.utils.snowflake_time(user.id)
                avatar = user.avatar.url if user.avatar else None
                embed_channel.set_thumbnail(url=avatar)
                embed_channel.add_field(name="Nom", value=user.name, inline=True)
                embed_channel.add_field(name="Bot ?", value=str(user.bot), inline=True)
                embed_channel.add_field(name="ID", value=user.id, inline=False)
                embed_channel.add_field(name="Compte créé le", value=creation.strftime("%d/%m/%Y %H:%M:%S"), inline=False)

            # Champs dynamiques seulement si présents
            if fleet_str:
                embed_channel.add_field(name="Flotte ennemie", value=fleet_str, inline=False)
            if attaquants_str:
                embed_channel.add_field(name="Attaquants", value=attaquants_str, inline=False)
            if arrival_str:
                embed_channel.add_field(name="Heures d'arrivée", value=arrival_str, inline=False)
            if coords_str:
                embed_channel.add_field(name="Coordonnées cibles", value=coords_str, inline=False)

            if channel:
                await channel.send(embed=embed_channel)

            # --- Embed privé ---
            if user:
                embed_user = discord.Embed(
                    title=f"Alerte pour {user.name}",
                    color=discord.Color.orange()
                )
                embed_user.add_field(name="Message", value=message, inline=False)
                if fleet_str:
                    embed_user.add_field(name="Flotte ennemie", value=fleet_str, inline=False)
                if attaquants_str:
                    embed_user.add_field(name="Attaquants", value=attaquants_str, inline=False)
                if arrival_str:
                    embed_user.add_field(name="Heures d'arrivée", value=arrival_str, inline=False)
                if coords_str:
                    embed_user.add_field(name="Coordonnées cibles", value=coords_str, inline=False)

                await user.send(embed=embed_user)

        except Exception as e:
            print("❌ Erreur Discord :", e)

    asyncio.run_coroutine_threadsafe(send_dynamic_embed(), bot.loop)

    # Retour JSON pour serveur si besoin
    response_data = {
        "ok": True,
        "discord_id": discord_id,
        "message": message,
        "fleet": fleet_normalized
    }

    return jsonify(response_data)




@app.route("/get_token", methods=["GET"])
def get_token():
    client_secret = request.headers.get("X-EXTENSION-SECRET")
    if client_secret != os.getenv("EXTENSION_SECRET"):
        log_request("/get_token", level="warning")
        return "Unauthorized", 401
    
    log_request("/get_token", level="info")  # client secret valide

    token = generate_extension_token()
    return {"token": token}

@app.route("/update_galaxy", methods=["POST"])
def update_galaxy():
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        log_request("/update_galaxy", level="warning")
        return "Unauthorized", 401

    token = auth_header.replace("Bearer ", "")
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=["HS256"])
        if payload.get("extension") != "E-univers_alarm":
            log_request("/update_galaxy", level="warning")
            return "Forbidden", 403
    except jwt.ExpiredSignatureError:
        log_request("/update_galaxy", level="warning")
        return "Token expired", 401
    except Exception:
        log_request("/update_galaxy", level="warning")
        return "Invalid token", 403

    data = request.json or {}
    if not data.get("players"):
        log_request("/update_galaxy", level="warning")
        return "Bad request", 400

    log_request("/update_galaxy", token_valid=True, message="Galaxy data received")

    # Traitement : génération CSV + mise à jour Google Sheet
    try:
        process_galaxy_data(data["players"])
    except Exception as e:
        log_request("/update_galaxy", level="error", message=str(e))
        return jsonify({"ok": False, "error": str(e)}), 500

    return jsonify({"ok": True})



# ---- Lancer Flask dans un thread ----
def run_flask():
    app.run(host="0.0.0.0", port=5000)

if __name__ == "__main__":
    threading.Thread(target=run_flask, daemon=True).start()
    bot.run(TOKEN)
