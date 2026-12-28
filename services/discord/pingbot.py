# pip install --no-deps discord.py==1.7.3    and    pip install aiohttp
import os
import discord

SERVER = os.environ.get("REVIVE_URL", "http://192.168.1.253:9500")
discord.http.Route.BASE = SERVER + "/api/v7"  # your server, never real Discord

client = discord.Client()


@client.event
async def on_ready():
    print("Logged in as", client.user)


@client.event
async def on_message(message):
    if message.content == "!ping":
        await message.channel.send("pong!")


client.run(os.environ["BOT_TOKEN"])  # a token from: revive_server.py addbot
