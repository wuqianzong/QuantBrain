# Running QuantBrain 24/7 on a Windows PC (WSL2)

Date: 2026-10-01. QuantBrain runs on Linux inside WSL2 on an always-on
Windows PC. The demo and live consoles run as systemd services that restart
automatically. A health check sends alerts. The consoles are reached from the
Mac through an SSH tunnel only.

The console now also runs natively on Windows without WSL. See
[windows-native-deployment.md](windows-native-deployment.md), which is the lighter option.
The same Linux setup also works unchanged on a cloud server.

## 1. Safety rules

- **Only one machine may run each instance.** Two consoles managing the same
  OANDA account would both move stops and could both enter trades. The
  advisory lock only works within one machine. Stop the Mac consoles before
  starting the PC services (section 6), and never start them again while the
  PC is running.
- **Never expose a console port to the internet or the LAN.** The console has
  no login: its control token is embedded in the page. The services always bind
  to 127.0.0.1. Use the SSH tunnel (section 7).
- **Live entries start disabled after every restart,** including Windows
  Update reboots and power cuts. Exits and stop management resume
  automatically. The health check alerts you. You re-enable entries in the
  console.
- **Broker-side protective stops stay at OANDA while the PC is down.** Dynamic
  exit management pauses until the service is back.
- **Credentials live only in `/etc/quantbrain/*.env` on the PC,** mode 640,
  never in Git.

## 2. Prepare Windows (once)

In an elevated PowerShell:

1. Install WSL with Ubuntu: `wsl --install -d Ubuntu-24.04`. Reboot if asked,
   then open Ubuntu once to create the Linux user.
2. Copy `ops/windows/wslconfig.example` to `%UserProfile%\.wslconfig`.
3. In Ubuntu, enable systemd: `sudo cp <repo>/ops/windows/wsl.conf /etc/wsl.conf`.
   Then run `wsl --shutdown` in PowerShell and open Ubuntu again.
   `systemctl is-system-running` should print `running` or `degraded`.
4. Run `ops/windows/setup-windows-host.ps1 -Distro Ubuntu-24.04`. It sets the
   PC never to sleep on mains power, installs and starts the OpenSSH server,
   and registers the "QuantBrain WSL" task that starts WSL at boot without a
   login. It asks for your Windows password, which Task Scheduler stores.
5. In Windows Settings, then Windows Update, set **active hours** to cover your
   trading day. Updates will still reboot the PC sometimes; the services come
   back on their own.
6. SSH key login. On the Mac, copy `~/.ssh/id_ed25519.pub` into
   `C:\Users\<you>\.ssh\authorized_keys` on the PC. For an administrator
   account the file is `C:\ProgramData\ssh\administrators_authorized_keys`
   instead. Then set `PasswordAuthentication no` in
   `C:\ProgramData\ssh\sshd_config` and restart sshd.

## 3. Get the code onto the PC

The installer takes the code either from GitHub at a release tag (preferred,
per the deployment guidelines) or from a copied folder.

- **From a release tag:**
  `sudo bash install.sh --ref v<version> --run-tests`. The release must be
  committed, tagged and pushed first. A private repository needs a deploy key or
  token on the PC.
- **From a copy, for a first trial:** copy the repository folder from the Mac
  to the PC (for example with `scp -r`), then run
  `sudo bash install.sh --source-dir <copied path> --run-tests`.

Run the installer inside Ubuntu from the repository's `ops/linux/` folder. It
installs packages, creates the `quantbrain` user and the folders, builds the
Python environment, runs the test suite (with `--run-tests`), and installs the
services and the health timer. It starts an instance only once that instance's
environment file exists.

## 4. Configure credentials and alerts

```bash
sudo cp /opt/quantbrain/app/ops/linux/env/demo.env.example   /etc/quantbrain/demo.env
sudo cp /opt/quantbrain/app/ops/linux/env/live.env.example   /etc/quantbrain/live.env
sudo cp /opt/quantbrain/app/ops/linux/env/health.env.example /etc/quantbrain/health.env
sudo nano /etc/quantbrain/demo.env   # practice account ID and token
sudo nano /etc/quantbrain/live.env   # live account ID and token, live-entry guard values
sudo chown root:quantbrain /etc/quantbrain/*.env && sudo chmod 640 /etc/quantbrain/*.env
```

When carrying over settings from the Mac's `.env` and `.env.live`:

- Copy the account IDs, tokens and live-entry guards.
- **Do not copy** `QB_PERFORMANCE_STATE_PATH`, `QB_LOG_DIR`, `QB_RUNTIME_DIR`
  or any other path. The templates set the right server paths, and the state
  files default into the runtime folder.
- Leave out the H3-era `QB_OANDA_*` settings, which the console does not use.

For phone alerts, install the ntfy app, choose a long random topic name, and
set `QB_ALERT_WEBHOOK_URL=https://ntfy.sh/<topic>` in `health.env`. Alerts
contain no account IDs, balances or credentials. Anyone who guesses the topic
can read them, so keep the name random.

## 5. Check the services before cutover

The services can be checked against demo first:

```bash
sudo systemctl start quantbrain@demo   # only after the Mac demo console is stopped (section 6)
systemctl status 'quantbrain@*'
journalctl -u quantbrain@demo -f
sudo systemctl start quantbrain-health.service && journalctl -u quantbrain-health -n 20
```

## 6. Cutover from the Mac (per instance, demo first)

1. On the Mac console, **disable new entries** and wait until no entry order
   is pending.
2. **Stop the Mac console:** Control-C in its Terminal window. Confirm the
   port is free with `curl -s localhost:8765/api/status` (8766 for live),
   which must fail.
3. **Copy the runtime state** to the PC, leaving out the lock file:
   - demo: the Mac's `logs/` folder goes to `/var/lib/quantbrain/demo/`;
   - live: the Mac's `runtime/live/` folder goes to `/var/lib/quantbrain/live/`.

   For example, run
   `rsync -a --exclude '*.lock' logs/ <pc>:/tmp/qb-demo/` from the Mac. Then
   on the PC run `sudo rsync -a /tmp/qb-demo/ /var/lib/quantbrain/demo/` and
   `sudo chown -R quantbrain:quantbrain /var/lib/quantbrain/demo`.
4. **Start the service:** `sudo systemctl restart quantbrain@demo` (or `@live`).
5. **Verify through the tunnel** (section 7):
   - the environment and account alias;
   - open positions show as managed;
   - exit checks are running;
   - the drift monitor and performance monitor are healthy;
   - the account currency.
6. **Re-enable entries** in the PC console when everything matches.
7. **Retire the Mac launchers** so they cannot be started by accident, for
   example by renaming `Start QuantBrain Live.command` to
   `Start QuantBrain Live.command.disabled`.

## 7. Open the consoles from the Mac

```bash
ssh -N -L 8765:127.0.0.1:8765 -L 8766:127.0.0.1:8766 <windows-user>@<pc-address>
```

Then open `http://localhost:8765` (demo) and `http://localhost:8766` (live).
This works on the home network. For access away from home, use a private
network such as Tailscale rather than opening SSH on the router.

## 8. Updates and rollback

- **Update:**
  1. Run the test suite on the Mac.
  2. Commit, tag and push a release.
  3. On the PC, run `sudo bash /opt/quantbrain/app/ops/linux/install.sh --ref <new tag> --run-tests`.

  The installer restarts both instances, so live entries become disabled;
  re-enable them after checking.
- **Rollback:** re-run the installer with the previous tag.
- Runtime state in `/var/lib/quantbrain` is never touched by updates.

## 9. Known limits

- **A power cut or internet outage stops dynamic exit management.** Only
  OANDA-side stops protect positions until the PC is back. A UPS covers short
  power cuts.
- **Windows Update reboots** restart the services and disable live entries;
  the alert tells you.
- **The boot task needs a check after the first reboot.** WSL started from a
  scheduled task without a login works on current WSL versions but has been
  unreliable on older ones. After the first reboot, check without logging in
  that the services run: watch for the health alert, or SSH in and run
  `wsl -d Ubuntu-24.04 systemctl status 'quantbrain@*'`. If WSL does not
  start, use Windows auto-login for this user and change the task trigger to
  "At log on".
- **No high availability.** This is a single machine. A cloud server is the
  upgrade path, using the same installer.
