<p align="center">
  <img src="design/AppIcon-1024.png" width="160" alt="Leftovers icon">
</p>

<h1 align="center">Leftovers</h1>

<p align="center">
  Clean up what your apps and agents left running.<br>
  A free, open-source menu-bar app for macOS.
</p>

<p align="center">
  <img src="docs/screenshots/agents-light.png" width="820" alt="Leftovers showing memory used by each coding-agent session">
</p>

---

## Why

Think of a house with kids running through it: each one grabs a plate, sets up at a
table, and runs off to the next thing. Coding agents work the same way. Each session
starts dev servers, builds and its own copy of every MCP server, then moves on and
leaves them running. The memory stays taken, swap fills up, and the Mac slows down.

Activity Monitor makes this hard to see. It sorts by memory in RAM, but a leak that has
been swapped out barely shows there. Leftovers reads each process's **footprint**:
RAM plus compressed plus swapped. That's the number macOS actually pays for.

> The case that started this project: a video-encoder helper showing **7 MB** in RAM
> while holding a **59 GB** footprint, idle for four days.

<p align="center">
  <img src="docs/screenshots/welcome-agents-light.png" width="420" alt="Welcome screen: agents leave a mess behind">
</p>

## What it does

- **Menu bar**: a dial whose needle shows memory in use, and a standard macOS menu:
  memory and swap bars at the top, then likely leaks, the apps using the most memory,
  and your agents, each with its real logo.
- **Overview**: your Mac's strength now and after a safe cleanup (memory, swap and disk,
  with the formula shown), memory and disk bars, and what's holding it back.
- **fseventsd watchdog**: restarts macOS's file-event service when it runs away
  (over **50 MB** or **10% CPU for 2 minutes**), with an alert in the menu bar, a
  notification with a Restart button, and automatic restarts after you allow it once.
  See [fseventsd watchdog](#fseventsd-watchdog).
- **Dashboard**: a sidebar window with these views.
  - **Disk**: your disk split into **System** (macOS, swap, updates, recovery), **Apps**
    (the apps you installed plus their support data and caches, per app, sortable) and
    **Yours**. Empties developer caches that rebuild themselves (Xcode build files,
    simulator caches, npm, pnpm, Yarn, Bun, pip, uv, Poetry, Homebrew, SwiftPM, CocoaPods,
    Gradle, Go, Cargo, Playwright), each only while nothing using it runs, and clears an
    app's caches while it's quit. Your code and documents are never touched. Opens
    instantly from the last scan and re-measures in the background.
  - **Advanced** (scanned only when you open them):
    - **AI Models**: Ollama, Hugging Face and LM Studio downloads. Removing an Ollama
      model keeps the parts another model shares.
    - **Docker**: unused images, stopped containers and build cache. Volumes are never
      offered: they can hold databases.
    - **node_modules**: every project's installed packages with when they were last
      installed. Projects something is working in are kept.
    - **Simulators**: simulators whose iOS version is gone, and runtimes no simulator uses.
    - **Snapshots**: local Time Machine snapshots (macOS asks for your password) and
      purgeable space.
  - **Low-disk warning**: one notification a day when under 10% free (can be turned off).
  - **Likely Leaks**: each one with a plain-language reason and a Quit button.
  - **Apps**: every app with all of its helper processes summed, with the app's own icon.
  - **Agents**: memory per coding-agent session (Claude Code, Codex, Gemini CLI, Cursor
    Agent, Aider, OpenCode), including everything it started, and the tool (MCP) servers
    that several sessions each run their own copy of.
  - **Worktrees**: git worktrees across your code folders. Ones whose work is already
    on main, including branches **squash-merged** on GitHub (which `git branch --merged`
    can't see), with no uncommitted changes and nothing working in them, are safe to
    remove, one at a time or all at once. Chips show how many are safe, have changes,
    are in use or aren't on main yet, and always add up. The check is read-only: git
    refuses to remove anything with uncommitted work, and branches are kept.
  - **Every table sorts** by any column, and the last reading's age ticks live.
  - **Scheduled**: every background job (LaunchAgent) in your account, with a readable
    schedule, next run, and whether it's running, waiting, off or failing. Run now,
    pause, resume, view its log, or move it to the Trash. Jobs that agents created are
    labelled, with what they're for and when they end.
  - **All Processes** and **Protected**.
- **Clean Up**: quits every likely leak in one step, after a standard confirmation.
- **Fast**: the window and the first reading appear in well under a second, and
  every refresh shows how long it took ("812 processes · 41 ms").
- **Dock and menu bar**: a normal Dock app with a menu-bar dial. Hide the Dock icon
  in Settings to keep just the dial. ⌘Q closes the window and Leftovers keeps
  watching; **Quit Leftovers** in the menu quits completely.
- **Settings**: Dock icon, close behavior, open at login, updates (with a notification
  when one is ready), refresh interval, menu-bar display, the fseventsd watchdog, and
  your protected apps.
- **What's new**: every release has short, plain notes in [CHANGELOG.md](CHANGELOG.md),
  written by Claude from the release's changes.
- **Command line for agents**: the same engine and safety rules, as text or JSON.

App logos come from the apps installed on your Mac. Nothing is downloaded.

<p align="center">
  <img src="docs/screenshots/overview-light.png" width="820" alt="Overview: your Mac's strength now and after cleanup">
</p>
<p align="center">
  <img src="docs/screenshots/disk-light.png" width="820" alt="Disk: system, apps and your files, and caches you can empty">
</p>
<p align="center">
  <img src="docs/screenshots/simulators-light.png" width="820" alt="Advanced: simulators that can never start again, with their sizes">
</p>

<p align="center">
  <img src="docs/screenshots/worktrees-light.png" width="49%" alt="Worktrees view">
  <img src="docs/screenshots/scheduled-light.png" width="49%" alt="Scheduled view">
</p>

<p align="center">
  <img src="docs/screenshots/leaks-light.png" width="49%" alt="Likely Leaks view">
  <img src="docs/screenshots/apps-dark.png" width="49%" alt="Apps view in dark mode">
</p>

### For agents that create background jobs

If your agent sets up a LaunchAgent, leave a note beside it so people can see what
it's for. Write `~/Library/Application Support/Leftovers/jobs/<label>.json`:

```json
{"purpose": "Nightly backup check", "createdBy": "Claude (Claude Code)",
 "createdAt": "2026-09-26T23:00:00Z", "endsOn": "2026-10-31T23:59:00Z"}
```

Leftovers shows the purpose as the job's name, tags it with who created it, and shows
when it ends.

## fseventsd watchdog

`fseventsd` is the macOS service that records every file change on your disk, for
Spotlight, Time Machine and any app watching files. After weeks of heavy file churn
(git worktrees, `node_modules`, builds) it can leak. The case that started this
feature: **20 GB of memory and 118% CPU** after 31 days, with **58 GB of swap**
full and the whole Mac crawling. Restarting it fixed everything in 30 seconds: launchd
starts a fresh copy at about **5 MB**. Excluding folders from Spotlight doesn't help,
because fseventsd records changes on the whole disk no matter what Spotlight indexes.

Leftovers watches it on every refresh:

| | Default | |
|---|---|---|
| Memory | over **50 MB** | footprint (RAM + compressed + swapped) |
| CPU | over **10% for 2 minutes** | brief build spikes don't count |
| Automatic restart | **on**, at most once every **30 min** | needs the helper, allowed once in Login Items |

All limits are adjustable in Settings.

- **Alerts**: a ⚠︎ on the menu-bar dial, a row in the menu and Overview, a card in
  Likely Leaks, and a notification with a **Restart fseventsd** button.
- **Restarts safely**: it asks fseventsd to quit so it saves its state, waits up to 60 s,
  checks that launchd started a new one, and ignores readings for 2 minutes while it
  settles. Every restart is logged with what it was using.
- **Never loops**: if it comes back over the limit soon after a restart, the wait
  doubles (up to a day). After three times, automatic restarts pause and Leftovers
  offers a one-click "raise the limit": its normal size on your Mac is simply above it.
- **Without the helper**: you still get alerts, and **Restart** asks for your password
  (macOS's own prompt). It never shows a password prompt on its own.

```sh
leftovers --fseventsd            # live reading against the limits (add --json)
leftovers --restart-fseventsd    # restart now (respects the cooldown; --force to skip it)
```

## What counts as a leak

| Rule | Condition |
|---|---|
| Hoarding | Footprint ≥ 2 GB, at least 4× what is in RAM, idle, running ≥ 1 hour |
| Orphaned dev process | node / python / bun / deno… whose terminal or agent is gone, idle ≥ 12 hours |
| Folder deleted | A dev process whose working folder no longer exists (e.g. a removed git worktree) |
| Large while idle | Footprint ≥ 8 GB, idle, running ≥ 1 hour |

All thresholds live in [`Classification/Thresholds.swift`](Sources/Leftovers/Classification/Thresholds.swift).

## What it never touches

Protection is checked before any leak rule runs, so a protected process can't become a
candidate:

- anything owned by root or another user
- core macOS processes (WindowServer, Dock, Finder, Spotlight, loginwindow, and more)
- macOS binaries under `/System`, `/usr` and `/sbin`, with one exception: on-demand
  XPC helpers. launchd relaunches those when needed, so one may be quit only
  while it's hoarding.
- Leftovers itself, and anything you protect

Before signalling a process, it checks the process ID still belongs to the same process
(by start time). It asks the process to quit first and forces it only after 3 seconds.

**The one exception: fseventsd.** It's a root process, but when it leaks the only fix
is restarting it, and that's safe: launchd starts a fresh one at once (apps that use
file events, like Time Machine and Spotlight, may rescan, hence the 30-minute limit on
automatic restarts). Reading its memory and CPU needs root too: without the helper,
Leftovers uses the setuid `/bin/ps` and `/usr/bin/top`, and shows "reading
unavailable" (never 0) if those fail. Restarting needs root, so Leftovers ships a tiny helper
(`LeftoversHelper`, a launchd daemon registered with `SMAppService`) that you allow once
in **System Settings › General › Login Items** (only for the signed app in
Applications; turning automatic restarts off removes it). It can change exactly one
thing: send SIGTERM to the root process started by launchd at
`/System/Library/Frameworks/CoreServices.framework/…/FSEvents.framework/Versions/A/Support/fseventsd`,
after checking its path and start time, and SIGKILL only if that same process is still
running 60 seconds later (a bloated fseventsd takes a while to save its state; a
SIGKILL loses its unsaved journal and is logged as such). Besides that it only reads
fseventsd's usage and reports its own version. After an update, a helper still running
from the old build exits by itself, so your approval is kept. It takes no input, runs one restart at a time, and accepts connections only
from Leftovers' bundle ID signed by the same developer team. There is no general "run
as root". Homebrew's `uninstall` removes it with the app. Without the helper, **Restart
fseventsd** asks for your administrator password (macOS's own prompt runs
`killall fseventsd`), and automatic restarts stay off. Switch the helper off in Login
Items at any time.

## Install

**Download:** [Leftovers.dmg](../../releases/latest/download/Leftovers.dmg), open it and drag
Leftovers to Applications. Builds are signed with a Developer ID and notarized by Apple,
so they open without warnings.

**Homebrew:**

```sh
brew install --cask arpwal/tap/leftovers
```

Requires macOS 14 Sonoma or later, on Apple silicon or Intel. Website:
[arpwal.github.io/leftovers](https://arpwal.github.io/leftovers/).

## Command line

The app binary doubles as a CLI, so scripts and coding agents can use it:

```sh
mkdir -p ~/.local/bin
ln -s "/Applications/Leftovers.app/Contents/MacOS/Leftovers" ~/.local/bin/leftovers

leftovers --report   # human-readable summary
leftovers --json     # machine-readable report (stable field names)
leftovers --clean    # quit every likely leak; protected processes are refused
leftovers --check-updates   # updater state and a check against the live feed
leftovers --jobs     # scheduled background jobs (add --json for agents)
leftovers --worktrees   # git worktrees and which are safe to remove (add --json)
leftovers --disk        # system, apps and yours, plus developer caches (add --json)
leftovers --fseventsd   # fseventsd's memory and CPU against the watchdog's limits (add --json)
leftovers --restart-fseventsd   # restart it (helper if allowed, else a password prompt;
                                # respects the 30-minute cooldown unless --force)
leftovers --help     # every command
```

An agent can run `leftovers --json`, read `likelyLeaks` and `duplicateToolServers`,
and decide what to do. It's the same data the app shows.

## Use it in Claude Code

Leftovers also ships as a Claude Code plugin. It runs inside Claude Code, with no app
needed. In Claude Code:

```
/plugin marketplace add arpwal/leftovers
/plugin install leftovers@leftovers
```

Then say "disk full", "free up space" or "clean up stale worktrees", or run
`/leftovers:leftovers`. Claude:

1. **Scans.** It shows your free space and where all the used space goes: you, other
   accounts on a shared Mac, apps, and macOS. It finds developer caches, Claude Code temp
   folders, old copies Chrome leaves behind, and your biggest folders. It finds git worktrees and checks each branch's PR on GitHub, so it catches
   squash merges too. It can also find leftover dev processes.
2. **Asks.** It shows what is safe, what you should review, and what it will keep. Then
   it asks you what to clear.
3. **Clears only what you said yes to.** It checks every item again first. It never
   force-removes a worktree, never deletes a branch, and never touches Poetry venvs,
   Docker volumes, or other accounts' files.

The scripts live in [`claude-plugin/skills/leftovers/scripts/`](claude-plugin/skills/leftovers/scripts/). They use
only Python's standard library. You can run them by hand too: start with
`python3 claude-plugin/skills/leftovers/scripts/disk_scan.py --help`.

## Privacy

Leftovers collects nothing and has no telemetry. Its only network request is a daily update
check (Sparkle, against this repository's release feed), which you can turn off in Settings.
Everything it reads comes
from the kernel on your Mac, and nothing leaves it.

## Build from source

```sh
swift build                    # debug build
swift run Leftovers        # run the menu-bar app
scripts/bundle.sh              # universal release .app in build/
SIGNING_IDENTITY_OVERRIDE=- scripts/sign.sh   # ad-hoc sign for local use (no fseventsd helper)
scripts/install-local.sh       # install (one copy only) and launch
swift test                     # unit tests, plus integration tests against real git
```

Maintainers: `scripts/release.sh` bumps the version (patch by default; pass `minor` or `major`), builds, notarizes and staples the app and DMG, publishes the GitHub release, updates the Homebrew tap and verifies the live download. Commits and tags are signed.
(configuration in [`packaging/release.env`](packaging/release.env)).

## Project layout

```
Sources/Leftovers/
  Sampling/        libproc + sysctl readers (footprint, CPU, argv, swap)
  Classification/  protection policy, leak rules, thresholds
  Agents/          agent-session attribution, duplicate tool servers
  Actions/         safe termination (identity check, TERM then KILL)
  Fseventsd/       fseventsd watchdog: reading, limits, restart policy, helper client
  Store/           sampling loop and app state
  UI/              menu-bar popover, dashboard, design tokens
  CLI/             --report, --json, --clean, --snapshot [--redact]
  Onboarding/      three-page welcome with its animations
Sources/LeftoversHelper/     the root helper (one XPC operation: restart fseventsd)
Sources/LeftoversHelperKit/  shared by both: XPC contract, fseventsd identity, signing checks
design/            icon sources (SVG)
docs/              website (GitHub Pages) and README screenshots
packaging/         Info.plist, icon, release config
scripts/           bundle, sign, notarize, release
```

## Support

Leftovers is free and will stay free. If it helped, [star the repository](https://github.com/arpwal/leftovers)
so other people can find it, and follow [@arpwal on X](https://x.com/arpwal) for what's next.
Bug reports and pull requests are welcome.

## License

MIT © Arpit Agarwal
