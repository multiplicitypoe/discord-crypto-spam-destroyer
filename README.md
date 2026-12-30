# Discord Crypto Scam Bot Destroyer

This bot helps mods deal with the “3-4 pictures of twitter or a crypto exchange” crypto scam spam. It checks known bad image hashes first, then (optionally) asks OpenAI to scan images to see if they are scams. Known images are deleted about half a second after they are posted, and brand new ones take 2-3 seconds while OpenAI looks at them. This curently costs 1 cent per day for a 250k member server that gets a lot of these scam attempts.

## What is this for?

These scams are repetitive, but hard to catch with the native Discord Automoderator, now that they stopped sending links to images, but rather direct uploads. Hashes catch the repeats quickly. The OpenAI vision step catches any new variants and makes this very hands-off. 

## What it does

- Watches channels in your server
- Checks every message with at least one image against the hash denylist. An image counts however the post shows it: attached, forwarded, an image link Discord unfurls (also when the preview only arrives in a later edit), a large link-preview image such as a tweet's photos, or a custom sticker. Images added to a post by an edit are checked too.
- Posts made through an app a member installed on their own account are held to that member, not the app.
- Animated images are judged on frames from across the animation, not just the first.
- An image too big to use as posted (over `MAX_IMAGE_BYTES`, or too many pixels to decode) is checked from Discord's scaled-down copy instead of being skipped.
- After a restart it catches up on image posts from the last 15 minutes in the full-scan channels.
- Deletes scams and optionally kicks, bans, softbans (ban+unban) based on your config, or just reports to a configured mod channel
- Optional OpenAI vision classification for unknown images.
- Only calls OpenAI if the message has N or more images (default 3) to keep costs down.
  - Channels listed in `FULL_SCAN_CHANNELS` skip that minimum, so every image post there goes to OpenAI.
  - Elsewhere, images from one account count together across its posts for two minutes once those posts span two channels, so a scam sprayed as single-image posts still reaches the minimum. `SPLIT_POST_MIN_CHANNELS` sets the channel count.
  - This uses `gpt-6-luna` by default with reasoning off, which analyzes about 100 images per $0.01 after automatic resizing.
- Removes a post with an image and a link whose site name is percent-encoded (`<https://%65%78...>`) straight away, however few images it has. The OpenAI scan then decides whether the author is actioned too; if it does not flag the image, the report card asks a mod to check. Mods are exempt, so they can share a scam with each other.
- `/add_hash` slash command lets mods upload an image to add its hash to the auto-delete/kick list.
- Posts a report card to the mod channel, built with Discord components v2: a link to the post, how many seconds it was up (from the edit, if that's what added the images), why it was caught, and the images. A run of posts from one account shares a card that lists every channel it hit. When some of the images are not on the denylist yet, the card says so and offers an Add hashes button. Every card also has a False positive button, which takes the post's images off the denylist and greys the card out. Undo on the greyed card puts both back.

## Screenshots

Known-bad hash match, removed and kicked in about half a second:

![Report card for a known hash match](data/screenshots/example_twitter_known_hashes.webp "Known hash report card")

OpenAI vision detection, after which a mod added the new image to the denylist:

![Report card for an OpenAI detection](data/screenshots/example_crypto_openai_detected.webp "OpenAI scan report card")

## Quick start (Linux, macOS, WSL)

1) Clone the repo:

```bash
git clone https://github.com/multiplicitypoe/discord-crypto-spam-destroyer.git
cd discord-crypto-spam-destroyer
```

2) Create `.env`:

(See `Where to get keys` below if you are not sure where to find these.)

```bash
DISCORD_TOKEN=...
OPENAI_API_KEY=...
MOD_CHANNEL=...
MOD_ROLE_ID=...
```
If you are configuring for multiple servers, see the appendix, then come back to step 2.5

2.5) Optional: make sure your APIs are working before you run the full bot:

```bash
make test-discord # Sends a preview of the report UI to your mod channel
make test-openai # Asks OpenAI if the images stored under known_bad_scam_images are scams and reports back to you
```

3) Run:

```bash
make run-bot
```

For Docker setup, see the Docker section below. 

Having trouble? Consider setting DEBUG_LOGS=true to print verbose logs for each message being processed

## Where to get keys

Discord bot token:
- https://discord.com/developers/applications
- Create an application -> Bot -> Reset Token
- Enable **Message Content Intent** in the Bot settings

OpenAI API key (optional if using hash-only mode):
- https://platform.openai.com/api-keys
- Create a key and paste it into `.env`
- If you are using restricted keys, enable `chat.completions` request access and make sure the key can call `gpt-6-luna`

Do not forget to copy your mod channel ID and mod role ID (right-click the channel or role -> Copy ID).

If you want hash-only mode (no AI image detection, just a fixed set of known bad images you can edit), omit `OPENAI_API_KEY` and set `HASH_ONLY_MODE=true`.

## Install and invite the bot

1) In the Discord Developer Portal, enable **Message Content Intent**.
2) Invite the bot with these permissions:
   - Read Messages, Send Messages
   - Attach Files / Allow Embeds
   - Manage Messages
   - Kick Members / Ban Members (only if you want auto-actions)
3) Ensure it has those read/attach/send permissions inside the Mod channel you specified in .env

## Environment variables

Required:

- `DISCORD_TOKEN` - bot token from Discord.
- `MOD_CHANNEL` - channel id or name for reports (omit if using multi-server config).
- `MOD_ROLE_ID` - restrict mod actions to a role (omit if using multi-server config).

Optional (defaults shown):

- `OPENAI_API_KEY` - **Highly recommended**. OpenAI key for vision classification.
- `OPENAI_MODEL` (gpt-6-luna) - model for image classification. `gpt-4.x` models run at temperature 0. `gpt-5` and `gpt-6` models run with reasoning effort `none`.
- `OPENAI_REASONING_EFFORT` (none) - reasoning effort for `gpt-5` and `gpt-6` models. Leave it at `none` unless you switch to a model that does not accept it.
- `OPENAI_IMAGE_DETAIL` (high) - OpenAI vision detail level. `low` squeezes the image into 512px, which leaves the text in a phone screenshot unreadable, and the model then guesses at what a page is. That kicked a member for a poe2db screenshot.
- `OPENAI_MAX_IMAGE_DIM` (1536) - longest side an image is resized to before it goes to OpenAI. Tall screenshots need the room to keep their text readable. `0` disables resizing.
- `HASH_ONLY_MODE` (false) - skip OpenAI and use hash denylist only.
- `MIN_IMAGE_COUNT` (3) - min images required before OpenAI is called. Hash checks still run on any message with images. Channels in `FULL_SCAN_CHANNELS` are exempt.
- `MAX_IMAGES_TO_ANALYZE` (10) - cap on images analyzed per message. Discord allows 10 attachments, so a scam can't hide behind four harmless images.
- `PARALLEL_IMAGE_CLASSIFICATION` (true) - sends each selected image to OpenAI at once and acts on the first confident scam verdict. Clean posts cost the same either way, since every image is scanned; only scam posts can cost a few extra requests. Set false to scan one image at a time, which is about a second slower per image
- `KNOWN_BAD_HASH_PATH` (data/bad_hashes.txt) - your own list, written by `/add_hash` and the Report button. Git ignores it.
- `DEFAULT_BAD_HASH_PATH` (data/default_bad_hashes.txt) - the list shipped with this repo, read only.
- `ACTION_HIGH` (softban) - `kick`, `ban`, `softban` (ban+unban, deletes recent messages), or `report_only` for high confidence.
- `ACTION_MEDIUM` (delete_and_report) - `delete_and_report` or `delete_only`.
- `ACTION_COOLDOWN_S` (60) - cooldown between auto kick/ban/softban actions for the same user; set to `0` to disable. Does not affect message deletion.
- `SOFTBAN_DELETE_DAYS` (1) - number of days of recent messages to purge when `ACTION_HIGH=softban` (passed to Discord's `delete_message_days`; max 7).
- `CONFIDENCE_HIGH` (0.85) - high confidence cutoff.
- `CONFIDENCE_MEDIUM` (0.65) - medium confidence cutoff.
- `REPORT_HIGH` (true) - also report high-confidence cases to mods.
- `REPORT_COOLDOWN_S` (20) - suppress duplicate reports per user during bursts.
- `REPORT_STORE_TTL_HOURS` (168) - keep report buttons alive across restarts for this many hours (7 days by default).
- `MESSAGE_PROCESSING_DELAY_S` (0.0) - delay all hash/AI processing for image messages; if another bot deletes the message during the delay, this bot skips it.
- `DEBUG_LOGS` (false) - verbose per-message logging for troubleshooting.
- `DOWNLOAD_TIMEOUT_S` (8.0) - image download timeout.
- `MAX_IMAGE_BYTES` (25000000) - largest file downloaded as posted. Bigger files are checked from Discord's scaled-down copy.
- `CHANNEL_ALLOWLIST` (empty) - comma-separated channel ids where the bot scans but only reports (no delete, kick, or ban). Good for evaluation and channels shared by non-mod team members. Threads and forum posts inherit from their parent channel, and channels inherit from their category — add a category id to cover everything inside it.
- `CHANNEL_IGNORELIST` (empty) - comma-separated channel ids the bot ignores entirely (no scanning). Same inheritance rules as allowlist. `CHANNEL_WHITELIST` is a deprecated alias for this.
- `ROLE_ALLOWLIST` (empty) - comma-separated role ids; members holding any listed role are scanned but only reported (no delete, kick, or ban).
- `ROLE_IGNORELIST` (empty) - comma-separated role ids; members holding any listed role bypass all scanning. `ROLE_WHITELIST` is a deprecated alias for this.
- `FULL_SCAN_CHANNELS` (empty) is a comma-separated list of channel ids where every post with an image is sent to OpenAI, whatever its image count. Use it for the channel where scam bots post most, since a bot's first post often has only one or two images. Hash checks and the other settings behave as usual, and `MAX_IMAGES_TO_ANALYZE` still caps images per post. Threads and forum posts inherit from their parent channel, and channels inherit from their category, like the allowlist. The bot logs each listed channel at startup and warns about one it cannot find.
- `HASH_ROLE_IDS` (empty) is a comma-separated list of role ids, besides the mod role, that may add hashes with `/add_hash` and the report card's buttons. Use it for junior mods, who have no kick or ban permission. Per server it is `hash_role_ids`.
- `SPLIT_POST_MIN_CHANNELS` (2) is how many different channels one account's recent posts must span before their images count together toward `MIN_IMAGE_COUNT`. 2 catches a scam sprayed across channels and leaves someone sharing screenshots in one conversation alone. Set 1 to count posts in one channel too, for example during a launch rush of scam spam, or 0 to turn the rule off. Per server it is `split_post_min_channels`.
- `MULTI_SERVER_CONFIG_PATH` - path to a multi-server JSON config file (advanced; see appendix below). For Docker, use a path under `data/`.
- `TZ` (America/Los_Angeles) - optional container timezone override so that your logs are readable

## Slash command

`/add_hash` - Upload an image to add its perceptual hash to the denylist. Use this when you spot a scam image before the model does. Mods can use it, as can anyone who can kick or ban and any role in `HASH_ROLE_IDS`. 
* Hashes live in two files under `data/`. `default_bad_hashes.txt` ships with this repo and changes when you pull. `bad_hashes.txt` is yours: this command and the Report button write only there, and git ignores it, so pulling never conflicts with hashes you added. The bot checks both. Hashes taken off with the False positive button go in `removed_bad_hashes.txt` beside your list, which git also ignores and which overrides the other two. Adding a hash again takes it back out of there.
* To hash a batch of images you know are scams, drop them in `data/known_bad_scam_images` and run `make hashes`. That adds to the default list, so run it only when you are changing the repo.
* If you maintain the repo and want hashes added through Discord to ship with it, run `make promote-hashes` and commit `data/default_bad_hashes.txt`.
* If you upgraded from a version that tracked `data/bad_hashes.txt` and `git pull` stops over it, run `cp data/bad_hashes.txt /tmp/mine && git checkout data/bad_hashes.txt && git pull && cp /tmp/mine data/bad_hashes.txt`.


## Running with Docker

```bash
# Make sure you created the .env file
# Build only:
make build-docker

# Run foreground container (stops/removes previous discord-crypto-spam-destroyer first):
make run-docker

# Optional helpers:
make stop-docker   # stop/remove named container only
make docker        # build then run

# Most of the arguments to docker run are for security hardening
docker build -t discord-crypto-spam-destroyer:latest .
docker run --rm --name discord-crypto-spam-destroyer --env-file .env -v "$(pwd)/data:/app/data" --read-only --tmpfs /tmp:rw,noexec,nosuid,nodev --cap-drop ALL --security-opt no-new-privileges --pids-limit 256 --memory 512m --cpus 1.0 --user "$(id -u):$(id -g)" discord-crypto-spam-destroyer:latest
```

## Tools

Generate hashes from known bad images:

```bash
make hashes
```

Test OpenAI vision on a sample image:

```bash
make test-openai
```

Send a dummy mod report to verify Discord permissions:

```bash
make test-discord
```

## Testing

```bash
make test
```

## Appendix: Multi-server configuration (advanced)

If you run one bot instance across multiple servers, you can provide per-server overrides in a JSON file and point to it with `MULTI_SERVER_CONFIG_PATH`. This is optional; single-server setup with `.env` is still the recommended path.

Security note: the bot only processes a subset of embedded image types (png/jpeg/webp/gif/bmp) and enforces a maximum pixel limit to avoid decompression bombs.

For AWS ECS/Fargate deployment instructions, see `infra/aws/README.md`.

`cp multi_server_config.json.example data/multi_server_config.json`, and then in your `.env`, which you still need, edit it to point at it (Docker users should keep it under `data/`):

```bash
MULTI_SERVER_CONFIG_PATH=data/multi_server_config.json
DISCORD_TOKEN=xxx
```

Each top-level key is a server id string. Values override any env defaults for that server. The only settings that cannot be overridden are the Discord bot token, hash file path, and report store TTL.

If any server is missing `mod_channel` or `mod_role_id` after merging defaults + overrides, the bot will refuse to start and log the missing server IDs.

Example JSON:

```json
{
  "123456789012345678": {
    "mod_channel": "mod-alerts",
    "mod_role_id": 111111111111111111,
    "action_high": "softban",
    "action_medium": "delete_and_report",
    "action_cooldown_s": 60.0,
    "confidence_high": 0.85,
    "confidence_medium": 0.65,
    "report_high": true,
    "report_cooldown_s": 20.0,
    "hash_only_mode": false,
    "openai_model": "gpt-6-luna",
    "message_processing_delay_s": 1.5,
    "min_image_count": 3,
    "max_images_to_analyze": 10,
    "download_timeout_s": 8.0,
    "max_image_bytes": 25000000,
    "softban_delete_days": 1,
    "debug_logs": false,
    "channel_allowlist": [],
    "channel_ignorelist": [],
    "role_allowlist": [],
    "role_ignorelist": [],
    "full_scan_channels": [],
    "hash_role_ids": []
  },
  "987654321098765432": {
    "mod_channel": "security-log",
    "mod_role_id": 222222222222222222,
    "action_high": "report_only",
    "action_medium": "delete_only",
    "hash_only_mode": true,
    "message_processing_delay_s": 2.0
  }
}
```
