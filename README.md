# TrueNAS App Updater

A small web app that keeps your TrueNAS apps up to date. It signs in to TrueNAS
over SSH as your admin user and runs the middleware through `sudo`, exactly
like you would by hand:

```bash
sudo midclt call -j app.pull_images reelflow '{"redeploy": true}'
```

- **Finds every app** on the NAS (`app.query`) and shows its state, version and pending updates.
- **One-click update** per app: pull the newest images and redeploy (the command above).
- **One-click upgrade** when the catalog has a newer app version (`app.upgrade`).
- **Nightly updates** of every app at a time and on days you choose, with a per-app on/off switch.
- **Smart redeploys:** after pulling, an app is only restarted if one of its images actually changed.
- **Web UI links:** each running app lists its published ports as small links (the app's own web UI first, e.g. `Open :8095`). They open `http://<the address you used for this page>:<port>`.
- **Pinned vs. floating image tags** are shown per app. For custom apps, click the tag to change it (e.g. `1.40.2` → `1.41.0`, or back to `latest`); the updater edits the Compose config and TrueNAS redeploys.
- **Live log** of every run, including the exact commands sent. History survives restarts.
- **Lifecycle log** with the Docker error, app, action and expandable output from TrueNAS.
- **Notifications** to Discord, Slack, ntfy, Gotify or any JSON webhook.
- **Optional dashboard password**, dark mode, works on a phone.

## Install on TrueNAS

### 1. Prepare TrueNAS

1. **System → Services → SSH**: start the service, tick *Start Automatically*, and in its
   settings enable **Allow Password Authentication**.
2. **Credentials → Users → admin** (or `truenas_admin`) → Edit:
   - enable **SSH password login**,
   - make sure the user can use sudo (*Allowed sudo commands*: **Allow all sudo commands**).
     Password-protected sudo is fine — the updater types the password for you.
3. Create a dataset for the updater’s settings, e.g. `tank/apps/app-updater`.

### 2. Install the app

**Apps → Discover Apps → ⋮ → Install via YAML**, paste [`compose.yaml`](compose.yaml), and edit:

| Setting | What to put |
|---|---|
| `TRUENAS_HOST` | The NAS’s LAN IP (not `localhost` — the container has its own network) |
| `TRUENAS_USERNAME` | `admin` or `truenas_admin` |
| `TRUENAS_PASSWORD` | That user’s password (used for SSH **and** sudo) |
| `TZ` | Your timezone, e.g. `America/New_York` — the nightly time uses it |
| volume | Your dataset path, mounted at `/data` |
| port | Any free port (default `8095`) |

Open `http://<nas-ip>:8095`, go to **Settings → Test connection**, then press **Update all now**
once to make sure everything works.

You can also leave the `TRUENAS_*` variables out and fill them in under **Settings** instead.
Values set in the environment always win and show as read-only in the UI.

### Image

`ghcr.io/palermostest25/truenas-app-updater:latest` is built by GitHub Actions on every push to
the default branch (amd64 + arm64). After the first build, make the package public on GitHub
(**Packages → truenas-app-updater → Package settings → Change visibility**) so TrueNAS can pull it
without credentials. Or build it yourself:

```bash
docker build -t truenas-app-updater .
```

## Find out why an update failed

Open the failed run under **Activity** and select **View lifecycle log** next to
the failed app. The link filters the TrueNAS lifecycle log to that app and run
window. Expand an entry to see the full Compose output.

Open **Lifecycle** directly to see recent entries from
`/var/log/app_lifecycle.log`, including failures triggered outside the updater.
Use **Show all recent entries** to remove the run window, or clear the app
filter to see other apps. The view reads up to 256 KiB of the current log
over SSH and sudo. Older entries may have rotated out of the file.

## What a full update does

For every app with **Nightly** turned on:

1. Syncs the catalog (`catalog.sync`) so new versions are visible.
2. If a newer catalog version exists → `app.upgrade` (turn off under *Install new app versions*).
3. Otherwise → `app.pull_images` with `redeploy: false`, then compares each container’s image with
   the freshly pulled tag (`docker inspect`). If anything changed → `app.redeploy`.
   Set **Redeploy → Always** to redeploy every app every time instead.
4. Removes dangling images (`docker image prune -f`) if anything was updated.

Stopped apps are skipped (or only have their images pulled, without being started, if you enable
*Include stopped apps*). Apps that are mid-deploy are skipped. One app failing doesn’t stop the rest.

The **Update** button on an app always does the full force-update: pull and redeploy.

If the updater is itself installed as a TrueNAS app, it recognises its own container, updates
everything else first, saves the run, and then hands its own redeploy to TrueNAS.

**Settings → App Updater → Update updater** checks for a new dashboard image.
It pulls the app's configured image tag and redeploys only when the image changed.
Let any active update runs finish first. Follow the check in **Activity**.
Use a tracking tag such as `latest` to receive future builds. If detection fails
on TrueNAS, set `UPDATER_APP_NAME` to the exact name of the updater app.

## Configuration

| Variable | Default | |
|---|---|---|
| `TRUENAS_HOST` | – | NAS IP or hostname |
| `TRUENAS_PORT` | `22` | SSH port |
| `TRUENAS_USERNAME` | `admin` | SSH user (must be allowed to sudo) |
| `TRUENAS_PASSWORD` | – | Password for SSH and sudo |
| `TZ` | `UTC` | Timezone for the schedule |
| `UPDATE_TIME` | `03:00` | Initial nightly time (then editable in the UI) |
| `WEB_PASSWORD` | – | Password-protect the dashboard |
| `NOTIFY_URL` | – | Webhook URL for notifications |
| `PORT` | `8080` | Port inside the container |
| `UPDATER_APP_NAME` | auto | Name of the updater’s own app, if auto-detection fails |

Everything else (schedule, days, behaviour, notifications) is set in the UI and stored in
`/data/config.json`.

## Security notes

- The admin password is stored in plain text in `/data/config.json` (mode `600`) or in the app’s
  environment. Anyone who can read either can administer your NAS — keep the dataset private and
  consider setting a dashboard password.
- The password is sent to `sudo` over stdin and never appears on a command line or in logs.
- The NAS’s SSH host key is saved on first connect and verified afterwards. If you reinstall
  TrueNAS, use **Settings → Forget host key**.

## Troubleshooting

| Message | Fix |
|---|---|
| *SSH login was rejected* | Wrong password, or *SSH password login* is off for the user, or the SSH service doesn’t allow password authentication. |
| *Connection refused* / *Timed out* | SSH service not running, wrong port, or wrong IP. |
| *sudo failed* | The user isn’t allowed to sudo, or the password is wrong. |
| *host key has changed* | NAS reinstalled or IP now points elsewhere → *Forget host key*. |
| Every app shows *redeploying to be safe* | `docker` couldn’t be run via sudo; updates still work, they just always redeploy. |

## Development

```bash
pip install -r requirements.txt
DATA_DIR=./data uvicorn app.main:app --reload --port 8080
```
