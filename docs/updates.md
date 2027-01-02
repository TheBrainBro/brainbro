# New versions

BrainBro tells admins when a newer version is out, and tells everyone what changed after an
update.

## A new version is out

Twice a day the server asks GitHub for the newest release of BrainBro (the
[latest release](https://docs.github.com/en/rest/releases/releases#get-the-latest-release)
endpoint: published releases only, never drafts or prereleases). When it is newer than the
version the server runs, admins see:

- a dot on their account menu, and on **About** in it;
- in About, and on top of Settings, Server, General, a note with the new version.

Both link to the release's page on GitHub, with what changed and how to upgrade. Other users
see nothing. Installing it is up to the admin: see [Upgrading](deployment.md#upgrading).

The request carries nothing about the server besides the request itself (GitHub sees its IP
address and a `BrainBro/<version>` user agent). Only the release's version and page are kept.
A failed check, offline or rate-limited, is tried again an hour later.

`UPDATE_CHECK=false` turns it off: the server never asks, and admins see nothing.

### On Umbrel

The Umbrel app runs with `UPDATE_SOURCE=umbrel`. The server then asks for the version the
BrainBro app store offers, in
[`brainbro-app/umbrel-app.yml`](https://github.com/TheBrainBro/brainbro-umbrel-app/blob/main/brainbro-app/umbrel-app.yml),
instead of the newest release: the store gets each version after its release, and the note
would otherwise point to an update the store doesn't have yet.

Next to **What's new**, the note has an **Update** button that opens BrainBro's page in the
umbrelOS app store (`/community-app-store/brainbro/brainbro-app`), where one click installs it.
The button goes to the same device BrainBro was opened from, on the dashboard's port 80. From
the [public address](deployment.md#public-address), a tunnel for example, it goes to
`umbrel.local` instead.

## What's new

After an update, each user sees once, in a corner, **BrainBro was updated to x.y.z**, with a
link to what changed in it. Opening the link or closing it hides it for good, on every device.

It needs no call from the server, so it shows with `UPDATE_CHECK` off too. People who join
after an update don't see it for the version they joined on.

## A star on GitHub

Once someone has used BrainBro for a while (an account at least 7 days old and 10 things saved,
sample content aside), closing **What's new** can give way, in the same corner, to one quiet
ask: **Am I being useful?**, with **Star on GitHub** and **Maybe later**. It only
follows the news, so it never interrupts anything, and only on a computer with a mouse: phones
are asked nothing. Someone who chose to star is never asked again; after **Maybe later**, not
for 120 days. The app never calls GitHub for it, and shows no star count. About always has a
**Star on GitHub** link too.

## How it works

- The version the server runs is the one in `backend/pyproject.toml`, which releases bump
  (`settings.APP_VERSION`). The session gives it as `version`.
- `apps.core.tasks.check_for_updates` runs every hour from beat, and asks only when the
  last answer is over 12 hours old, so a new server asks within an hour of starting. The answer
  is kept on `ServerSettings` (`latest_version`, `latest_url`, `update_checked_at`).
- The session gives admins `update_available` (`{version, url, source}`, or `null`) and every user
  `updated_to`, the version they haven't been told about yet. `POST /api/auth/version-seen/`
  marks it seen (`Profile.seen_version`). A profile without one starts at the running version
  without being told.
- The session gives every user `ask_for_star` (`apps.accounts.stars`). `POST
  /api/auth/star/` with `answer` `starred` or `later` keeps the choice
  (`Profile.star_answer`, `Profile.star_asked_at`).
