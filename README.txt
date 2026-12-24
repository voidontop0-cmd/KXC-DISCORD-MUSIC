DISCORD VC MUSIC BOT - RAILWAY

Files: bot.py, requirements.txt, Dockerfile.

RAILWAY DEPLOY:
1. Put these three files in the root of a GitHub repository.
2. Railway -> New Project -> Deploy from GitHub Repo.
3. In Service -> Variables, add DISCORD_TOKEN with your bot token.
4. Deploy and check logs for 'Discord VC Music Bot ready'.

DISCORD DEVELOPER PORTAL:
- Create an application and add a Bot.
- Copy the bot token into Railway as DISCORD_TOKEN.
- Invite it with bot and applications.commands scopes.
- Give it View Channels, Send Messages, Connect and Speak permissions.
- Slash commands: /play, /skip, /pause, /resume, /stop, /queue, /leave.

Keep the bot token private. Do not upload it to GitHub.
This is a music bot only; it does not record voice chat.
