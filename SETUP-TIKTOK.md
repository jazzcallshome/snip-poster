# Connecting Snip Poster to TikTok

When this is done, Snip Poster uploads each video to your **TikTok drafts** at its
scheduled time. TikTok sends a notification to your phone; you tap it, paste the
caption and post. Plan on 45–60 minutes, most of it waiting on TikTok.

You'll need: your TikTok login, an email address, and a free GitHub account.
Button names on TikTok's site change now and then, so they may not match exactly.

---

## Part 1: A small website (GitHub Pages, free, ~10 min)

TikTok requires every app, even a private test one, to have a website with Terms
and Privacy pages that you prove you own. The pages are already written for you in
the `website` folder.

1. Sign up at **github.com** (free) if you don't have an account. Note your username.
2. Click **+** (top right) → **New repository**.
   - Repository name: exactly **`YOURUSERNAME.github.io`** (your GitHub username).
   - Leave it **Public**. Click **Create repository**.
3. On the new repository page click **uploading an existing file**, drag in
   `index.html`, `terms.html`, `privacy.html` and `style.css` from the `website`
   folder, then click **Commit changes**.
4. After a minute, open **https://YOURUSERNAME.github.io**. You should see the
   Snip Poster page. (If not: repository **Settings** → **Pages** → Source
   "Deploy from a branch", branch **main**, **Save**, and wait a minute.)

Your three URLs:
- Website: `https://YOURUSERNAME.github.io/`
- Terms: `https://YOURUSERNAME.github.io/terms.html`
- Privacy: `https://YOURUSERNAME.github.io/privacy.html`

---

## Part 2: Your TikTok developer app (~20 min + waiting)

1. Go to **developers.tiktok.com** and log in (or sign up with your email).
2. Click your **profile icon** → **Manage apps** → **Connect an app**. Choose your
   individual account as the owner → **Confirm**.
3. Fill in **App details**:
   - **App icon**: `website/icon.png`
   - **App name**: `Snip Poster` (TikTok rejects names containing "TikTok")
   - **Category**: Entertainment (or the closest match)
   - **Description**: `Uploads my own lyric videos from my Mac to my TikTok drafts.`
   - **Terms of Service URL** and **Privacy Policy URL**: from Part 1
   - **Platforms**: tick **Desktop** and enter your website URL
4. Prove you own the website: click **URL properties** (top of the app page) →
   **Verify properties** → **URL prefix** → enter `https://YOURUSERNAME.github.io/`.
   Download the signature file it gives you, upload that file to your GitHub
   repository the same way as Part 1 step 3, wait a minute, then click **Verify**.
5. Switch the toggle next to the app name from **Production** to **Sandbox** →
   **Create Sandbox**. Name it `Snip Poster test`, choose to copy the production
   setup, **Confirm**. (A sandbox works for your own accounts without TikTok's review.)
   If URL properties shows as unverified in the sandbox, repeat step 4 there.
6. In the sandbox, under **Products** click **Add products** and add:
   - **Login Kit**: under Desktop, set the **Redirect URI** to exactly
     `http://localhost:8765/tiktok/callback/` (with the slash at the end; the
     Snip Poster dashboard has a Copy button for it).
   - **Content Posting API**: leave **Direct Post** switched **off**.
7. Under **Scopes**, make sure **`user.info.basic`** and **`video.upload`** are added.
8. Open **Sandbox settings** → **Target users** → **Add account**, and log in with
   the TikTok account you want to post to. It can take up to an hour to appear.
9. Click **Apply changes**.
10. With the toggle still on **Sandbox**, find **Client key** and **Client secret**
    under App details. You'll paste these into Snip Poster next.

---

## Part 3: Connect Snip Poster (~2 min)

1. Open **Jazz's Snip Poster** from Applications (or the scissors icon in the menu bar).
2. Under **TikTok connection**, paste the **Client key** and **Client secret** and
   click **Save keys**. Paste them only into the dashboard. They're stored only on
   this Mac; don't paste them into chats or emails.
3. Click **Connect TikTok account**, sign in, and approve. You'll come back to the
   dashboard showing **Connected**, with **Send to my TikTok drafts** selected.
4. Test it: click **Send newest to TikTok**. Within a minute or two the video shows
   **In TikTok drafts**, and TikTok on your phone gets an inbox notification.

---

## Good to know

- **5 drafts per day.** TikTok accepts at most 5 API drafts per account in any 24 hours
  (uploading yourself in the TikTok app or on tiktok.com doesn't count). After 5,
  Snip Poster switches the rest of the day's posts to the uploader on your Mac, so
  you still get up to your daily limit (max 10).
- **Away from the Mac?** If nobody has touched the keyboard or mouse for 5 minutes when
  a Mac-uploader post comes up, it waits instead of opening windows. When you're back,
  waiting posts open one at a time, a few minutes apart. Waiting posts also show on
  the dashboard with an **Open now** button.
- **Captions.** TikTok's API can't fill in the caption on a draft. When a draft arrives,
  Snip Poster copies its caption to your Mac's clipboard. With **Universal Clipboard**
  (iPhone on the same Apple ID, Bluetooth, Wi-Fi and Handoff turned on) you can paste
  it straight into TikTok on your phone. The dashboard also has **Copy caption**.
- **Finish drafts within about a day**, or TikTok may discard them.
- **If something fails**, a scheduled video goes back in the queue and you get a Mac
  notification with the reason. Post Now falls back to opening the uploader on the Mac.
- **If the sandbox won't accept uploads**, the next step is TikTok's app review
  (Production → **App review**: describe each product and scope and upload a short
  demo video). TikTok can decline apps it sees as personal tools, which is why the
  sandbox comes first.
- **To disconnect**, press **Disconnect** in the dashboard, and remove Snip Poster in the
  TikTok app under Settings → Security → Manage app permissions.
