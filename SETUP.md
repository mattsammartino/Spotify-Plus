# Crate: setup guide (no coding needed)

Do this on a computer. It takes about 45 minutes. When you're done, the app works on your phone too.

**What you need**
- Spotify **Premium**. Spotify requires it for personal apps like this one.
- A free **GitHub** account, which hosts the app and runs the weekly job: https://github.com/signup
- A free **ListenBrainz** account, which supplies the song suggestions and charts: https://listenbrainz.org (you sign in with a free MusicBrainz account)

Wherever this guide says `YOURNAME`, use your GitHub username.

---

## Step 1: Put the files on GitHub

1. Unzip `crate.zip` on your computer.
2. On GitHub, click **+** (top right), then **New repository**.
   - Repository name: `crate`
   - Choose **Public**. Free hosting needs it. No passwords or keys are stored in these files.
   - Click **Create repository**.
3. On the new page, click the **uploading an existing file** link.
4. Drag in **`index.html`**, **`config.json`**, **`SETUP.md`** and the **`automation`** folder. Then click **Commit changes**.
5. Add the weekly-job file by hand. Its folder starts with a dot, so your computer hides it and you can't drag it in.
   - Click **Add file**, then **Create new file**.
   - In the name box, type exactly: `.github/workflows/weekly.yml` (the `/` characters create the folders).
   - Open `weekly.yml` from the unzipped files in a text editor (Notepad or TextEdit). If you can't see it, the file is also in the zip as `weekly.yml.txt`. Copy everything and paste it into the GitHub box.
   - Click **Commit changes**.

## Step 2: Turn on the website

1. In your `crate` repository, open **Settings**, then **Pages** (left menu).
2. Under **Build and deployment**, set Source to **Deploy from a branch**, Branch to **main**, folder **/ (root)**. Click **Save**.
3. Wait 1–2 minutes and refresh the page. It will show your site address:
   `https://YOURNAME.github.io/crate/`

## Step 3: Create your Spotify developer app

1. Go to https://developer.spotify.com/dashboard and log in with your Spotify account.
2. Click **Create app**.
   - App name: `Crate`. Description: `Personal playlist helper`.
   - **Redirect URI**: `https://YOURNAME.github.io/crate/`. Include the `https://` and the slash at the end, then click **Add**. It must match exactly.
   - Under "Which API/SDKs", tick **Web API**.
   - Accept the terms and click **Save**.
3. On the app page, copy the **Client ID** and keep it for step 5.
4. Optional, for friends (up to 4 more people, each needs Premium): open **Settings**, then **User Management**, and add each person's name and the email on their Spotify account.

## Step 4: Get your ListenBrainz user token

1. Go to https://listenbrainz.org and click **Sign in**. If you don't have an account, create a free MusicBrainz account when it asks, then come back and sign in.
2. Go to https://listenbrainz.org/settings/
3. Copy your **User token**. It looks like `xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx`. Treat it like a password.

## Step 5: Open the app

1. Visit `https://YOURNAME.github.io/crate/`. Add it to your phone's home screen if you like.
2. Paste in your Client ID and ListenBrainz user token, then tap **Save**.
3. Tap **Log in with Spotify** and approve.
4. Try the tabs:
   - **Suggest**: pick a playlist and get songs that fit it. You choose what gets added.
   - **Sort recent plays**: songs you've played lately that aren't in any playlist, each with a suggested playlist.
   - **Weekly picks**: builds "Crate · Weekly Picks" now.
   - **Genre top 10s**: one playlist per genre from what ListenBrainz listeners played this week.
   - **Forgotten faves**: songs you used to love but haven't played lately.

Friends open the same link, enter the same Client ID, and use **their own** ListenBrainz token. Everything they build goes into their own Spotify account.

## Step 6: Turn on the weekly automation

1. In the Crate app (not GitHub), open the **Settings** tab, tap **Create automation key** and approve on Spotify. Copy the long key that appears. **Treat it like a password.**
2. In your `crate` repository on GitHub, open **Settings**, then **Secrets and variables**, then **Actions**, then **New repository secret**. Add these three, one at a time:

   | Name | Value |
   |---|---|
   | `SPOTIFY_CLIENT_ID` | your Spotify Client ID |
   | `LISTENBRAINZ_TOKEN` | your ListenBrainz user token |
   | `SPOTIFY_REFRESH_TOKEN` | the automation key from step 6.1 |

## Step 7: Let the job renew its own key

Spotify can replace the automation key each time it's used. This step gives the weekly job permission to save the new one.

1. Go to https://github.com/settings/personal-access-tokens/new
2. Token name: `crate-secrets`. Expiration: the longest it allows. **Add a calendar reminder to renew it before it expires.**
3. Repository access: **Only select repositories**, then pick `crate`.
4. Permissions: under **Repository permissions**, set **Secrets** to **Read and write**.
5. Click **Generate token** and copy it.
6. Add it as a fourth repository secret named `GH_PAT` (same place as step 6.2).

## Step 8: Test it

1. In your repository, open the **Actions** tab. If GitHub asks, click the button to enable workflows.
2. Click **Weekly playlists**, then **Run workflow**, then **Run workflow**.
3. After a minute or two you should see a green tick, and new "Crate ·" playlists in Spotify.

From then on it runs every Monday at about 7am Sydney time (6am in winter). GitHub sometimes starts scheduled runs late.

---

## Changing settings

Open `config.json` in your repository, click the pencil icon, edit it and click **Commit changes**.
- Turn a genre on or off: set `"enabled": true` or `false`.
- Turn automatic forgotten favourites on: `"forgotten_favourites": true`
- Rename playlists: change the `..._name` / `..._prefix` values. The app will make new playlists under the new names, and you can delete the old ones in Spotify.

## If something goes wrong

- **"INVALID_CLIENT: Invalid redirect URI"**: the Redirect URI in your Spotify app must be exactly `https://YOURNAME.github.io/crate/` (check the trailing slash). The setup screen shows the exact address to use.
- **"Spotify refused (403)"**: the account isn't on Premium, or it isn't added under User Management (step 3.4).
- **The weekly job fails with "rejected the automation key"**: create a new key (step 6.1) and update the `SPOTIFY_REFRESH_TOKEN` secret.
- **The weekly job fails on "Save updated Spotify key"**: the `GH_PAT` secret is missing or expired (step 7).
- **The weekly job stopped running**: GitHub may switch off scheduled jobs after about 60 days with no changes to the repository. Re-enable it in the Actions tab, or make any small edit to `config.json`.
- **Some songs are missing or odd**: some suggestions can't be found on Spotify and are skipped. Genres come from MusicBrainz community tags, so sorting is sometimes imperfect, and ListenBrainz has a smaller audience than Spotify, so suggestions for niche artists can be thin.
- **"ListenBrainz didn't accept your user token"**: copy it again from https://listenbrainz.org/settings/ and paste it under **Change keys** (and into the `LISTENBRAINZ_TOKEN` GitHub secret).

Spotify changed its developer rules in 2024 and again in 2026, and could change them again. If a feature suddenly breaks, that may be the cause.
