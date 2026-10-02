# Running QuantBrain 24/7 on a Windows PC (native, no WSL)

Date: 2026-10-02. The demo and live consoles run directly on Windows with
Python. Nothing else needs installing: no WSL, no Ubuntu, no Docker. The same
code and launchers still run on the Mac.

| | Mac | Windows |
| --- | --- | --- |
| Start by hand | `Start QuantBrain Demo.command` / `Start QuantBrain Live.command` | `Start QuantBrain Demo.bat` / `Start QuantBrain Live.bat` |
| Start at boot, restart after a crash | — | `ops\windows\install-console-autostart.ps1` |

## 1. Safety rules

- **Only one machine may run each instance.** The console's lock stops a second
  copy on the same machine, but it cannot see another machine. Two consoles on
  the same OANDA account would both move stops and could both enter trades.
  Before you start the PC, close the Mac console windows (Control-C). Don't
  start them again while the PC is running.
- **Demo and live are separate instances.** Demo uses `.env.demo` (or `.env`),
  port 8765 and `logs\`. Live uses `.env.live`, port 8766 and `runtime\live\`.
  Each one has its own lock, state files and scheduled task.
- **Live entries start disabled after every restart,** including Windows
  Update reboots, power cuts and automatic crash restarts. Exits and stop
  management resume on their own. You re-enable entries in the live console.
- **Broker-side protective stops stay at OANDA while the PC is down.** Dynamic
  exit management pauses until the console is back.
- **Never expose a console port to the LAN or the internet.** The console only
  binds to 127.0.0.1, and it has no login.
- **Credentials live only in the `.env*` files on the PC.** Never commit them.

## 2. Install Python and QuantBrain (once)

1. Install Python 3.11 or newer from python.org. Tick **Add python.exe to
   PATH**. (Miniconda works too: create an env named `QuantBrain`. The launchers
   find it.)
2. Copy the repository to the PC, for example `C:\QuantBrain`. A git clone
   works. **Do not put it under OneDrive** (Desktop, Documents or Pictures are
   often synced). Syncing locks state files mid-write. A plain folder such as
   `C:\QuantBrain` avoids that.
3. In PowerShell, in the repository folder:

   ```powershell
   py -3 -m venv .venv
   .venv\Scripts\python -m pip install -e .
   ```

   The launchers prefer `.venv`, then a conda env named `QuantBrain`, then the
   `py` launcher. To use a different Python, set `QB_PYTHON` to its full path.

   Run the test suite once on the PC; it should end with `OK`:

   ```powershell
   .venv\Scripts\python -X utf8 -m unittest discover -s tests -p "test_*.py"
   ```
4. Copy the env files from the Mac: `.env` (or `.env.demo`) and `.env.live`.
   Copy the runtime state too, so the PC carries on from where the Mac stopped.
   Do this **after** stopping the Mac consoles. Copy the whole `logs\` folder
   (demo) and the whole `runtime\live\` folder (live), but leave out the
   `control_console.lock` files.

## 3. Check it by hand

Double-click `Start QuantBrain Demo.bat`. The browser opens
http://127.0.0.1:8765. Check that the account shows as connected and the rule
worker reaches HEALTHY. Close the window, or press Control-C, to stop it. Then
do the same with `Start QuantBrain Live.bat` (http://127.0.0.1:8766).

## 4. Run at boot, 24/7

In an **Administrator** PowerShell, in the repository folder, register one task
per instance you want running:

```powershell
powershell -ExecutionPolicy Bypass -File ops\windows\install-console-autostart.ps1 -Instance demo
powershell -ExecutionPolicy Bypass -File ops\windows\install-console-autostart.ps1 -Instance live
```

Each run does the following:

- Sets the PC never to sleep or hibernate on mains power.
- Asks for your Windows password. Task Scheduler stores it, so the console
  starts at boot without anyone logged in.
- Registers the task (`QuantBrain Demo Console` or `QuantBrain Live Console`)
  and starts it. The task runs the console with `--supervise`, which restarts it
  10 seconds after a crash. The delay grows to 5 minutes if it keeps failing.
  A 5-minute watchdog trigger starts the task again if the whole process dies.
  Only one copy ever runs.

The task runs in the background with no window. Open the console in a browser
on the PC. Logs go to `logs\quantbrain.jsonl` (demo) and
`runtime\live\quantbrain.jsonl` (live).

Pause, resume or remove an instance:

```powershell
Disable-ScheduledTask -TaskName 'QuantBrain Live Console'; Stop-ScheduledTask -TaskName 'QuantBrain Live Console'
Enable-ScheduledTask  -TaskName 'QuantBrain Live Console'; Start-ScheduledTask -TaskName 'QuantBrain Live Console'
powershell -ExecutionPolicy Bypass -File ops\windows\install-console-autostart.ps1 -Instance live -Remove
```

Don't double-click a `.bat` while that instance's task is running. The launcher
sees the running console and only opens the browser, which is harmless, but
there is no need.

## 5. Windows settings

- Windows Update: set **active hours** to cover your trading hours, so restarts
  happen outside them. After a restart the tasks bring the consoles back, and
  live entries are disabled until you re-enable them.
- Power: on a laptop, keep it on mains power, and set closing the lid to "Do
  nothing".

After registering, open Task Scheduler and check each task's second trigger.
It should repeat every 5 minutes for a duration of **Indefinitely**. Some
Windows versions default to one day; if so, set it to Indefinitely.

## 6. Telegram notifications

The consoles send messages to a private Telegram bot. One bot serves both
instances; each message starts with `[DEMO demo]` or `[LIVE live]`.

| Category | Sent when |
|---|---|
| Transaction | A trade opens, closes (stop-loss, take-profit or exit strategy, with P/L) or is partly closed |
| Security | A trade is opened that QuantBrain did not place; new entries are switched on or off; funds are transferred |
| Warning | A worker cycle fails, the drift monitor worsens, an order is rejected, a margin call starts (the same warning at most once per 30 minutes) |
| Info | A console starts or stops. After a live restart, entries are disabled and this message is the reminder |

Routine stop-loss adjustments are not sent; they happen every minute.
Messages contain no account IDs, tokens or balances.

Set it up once:

1. In Telegram, open **@BotFather**, send `/newbot`, and follow the prompts. It
   replies with a bot token like `123456789:AA...`. Treat it like a password.
2. Open your new bot in Telegram and send it any message, such as "hi".
3. Put the token in **both** `.env.live` and `.env` (or `.env.demo`):
   `QB_NOTIFY_TELEGRAM_BOT_TOKEN=<token>`.
4. Find your chat ID and add it to both files as `QB_NOTIFY_TELEGRAM_CHAT_ID=<id>`:

   ```powershell
   .venv\Scripts\python -m quantbrain.notifications telegram-chat-id live
   ```

5. Send a test message, which should arrive in Telegram within seconds:

   ```powershell
   .venv\Scripts\python -m quantbrain.notifications test live
   ```

6. Restart the consoles (Stop/Start their scheduled tasks) so they load the
   settings.

The console cannot report that it is down, so a separate health check covers
that. Register it after the console tasks:

```powershell
powershell -ExecutionPolicy Bypass -File ops\windows\install-health-task.ps1
```

Every 2 minutes it checks both consoles. It sends to the same Telegram bot,
reading the settings from `.env.live`, when a console:

- is unreachable twice in a row;
- restarts;
- has its entries switched on or off.

Its output also goes to `logs\health_check.log`. In Task Scheduler, confirm its
trigger repeats every 2 minutes **Indefinitely**.

## 7. Viewing the console from the Mac

The console only listens on the PC itself. To see it from the Mac, use an SSH
tunnel. Install the OpenSSH server once in an Administrator PowerShell:

```powershell
Add-WindowsCapability -Online -Name (Get-WindowsCapability -Online | Where-Object Name -like "OpenSSH.Server*").Name
Set-Service -Name sshd -StartupType Automatic; Start-Service sshd
```

Then set up key login:

1. Put the Mac's `~/.ssh/id_ed25519.pub` in `C:\Users\<you>\.ssh\authorized_keys`.
   For an administrator account, use
   `C:\ProgramData\ssh\administrators_authorized_keys` instead.
2. Set `PasswordAuthentication no` in `C:\ProgramData\ssh\sshd_config`.
3. Restart sshd.

On the Mac, run
`ssh -N -L 8765:127.0.0.1:8765 -L 8766:127.0.0.1:8766 <user>@<pc>` and open
http://127.0.0.1:8765. Only do this while the Mac's own consoles are stopped,
because they use the same ports. This works on the home network. For access
away from home, use a private network such as Tailscale rather than opening SSH
on the router.

## 8. Moving from the Mac (one instance at a time, demo first)

1. On the Mac console, disable new entries and wait until no entry order is
   pending.
2. Stop the Mac console (Control-C). Check that
   `curl -s localhost:8765/api/status` (8766 for live) fails.
3. Copy the state to the same place in the PC's repository folder, leaving out
   `control_console.lock`:
   - demo: the Mac's `logs/` folder;
   - live: the Mac's `runtime/live/` folder.
4. Start it by hand with the `.bat` once (section 3) and check the console:
   - the account, alias and currency;
   - open positions show as managed;
   - exit checks are running;
   - the drift monitor and performance monitor are healthy.
5. Close it, register the task (section 4), and check again through the
   tunnel.
6. Re-enable entries.
7. Rename the Mac launcher (for example to
   `Start QuantBrain Demo.command.disabled`) so it cannot be started by
   accident.

## 9. Updating

1. Run the tests on the Mac and push.
2. On the PC, update the repository (`git pull`, or copy the files) and run
   `.venv\Scripts\python -m pip install -e .`.
3. Restart each task with `Stop-ScheduledTask` then `Start-ScheduledTask`.
   Live entries come back disabled; re-enable them after checking the console.
