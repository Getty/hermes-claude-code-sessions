# A Windows machine as a host

Walk the user through these steps one at a time. Hermes runs no admin command and installs
nothing: the user runs every step on the Windows machine themselves, then asks you to take the
host up with `claude_hosts` `add`, which checks the result.

## 1. OpenSSH Server

In a PowerShell opened with "Run as administrator" (the account must be in the Administrators group):

- Install the optional feature: Start, type "Optional features", add **OpenSSH Server**; or
  `Get-WindowsCapability -Online | Where-Object Name -like 'OpenSSH.Server*' | Add-WindowsCapability -Online`.
  Windows Server 2025 has it installed already; only start it.
- Start the service and have it start with Windows:
  `Start-Service sshd` and `Set-Service -Name sshd -StartupType Automatic`.
- The firewall rule: `Get-NetFirewallRule -Name OpenSSH-Server-In-TCP` must find it with
  `Enabled` `True` (installing creates it; it lets in TCP port 22).

## 2. Key login

The plugin logs in with a key only (ssh runs with `BatchMode=yes`, no password prompt).

- No key pair yet: on the Hermes machine (the Windows machine itself in the `localhost` case,
  step 5) run `ssh-keygen -t ed25519` and accept the default file. The public key is
  `id_ed25519.pub` in the `.ssh` folder of the home directory (on Windows `%USERPROFILE%\.ssh`).
- A key with a passphrase needs a running ssh-agent holding it; `BatchMode` cannot ask for the
  passphrase, and `add` reports `auth`. On Windows the ssh-agent service is disabled by default:
  in an admin PowerShell `Get-Service ssh-agent | Set-Service -StartupType Automatic` and
  `Start-Service ssh-agent`, then `ssh-add` as the user Hermes runs as.

Put the one line of the public key into a file on the Windows machine:

- Account in the Administrators group: in `C:\ProgramData\ssh\administrators_authorized_keys`,
  which takes the place of the user file for these accounts.
- Any other account: in `%USERPROFILE%\.ssh\authorized_keys`.
- Either file may end without a final newline. A plain append then glues the new key onto the
  last line and breaks both keys. Append so that the key starts on a new line, in PowerShell,
  with the key in single quotes, so that a `$` in its comment stays as it is. For an account in
  the Administrators group, in the admin PowerShell:

  ```powershell
  $f = "$env:ProgramData\ssh\administrators_authorized_keys"
  $k = '<the public key line>'
  Add-Content -Path $f -Value "`r`n$k"
  ```

  For any other account, in a PowerShell of that user; the `.ssh` folder may not exist yet, and
  `Add-Content` creates no folder, so the first line creates it (nothing happens if it is there):

  ```powershell
  New-Item -Force -ItemType Directory -Path "$env:USERPROFILE\.ssh" | Out-Null
  $f = "$env:USERPROFILE\.ssh\authorized_keys"
  $k = '<the public key line>'
  Add-Content -Path $f -Value "`r`n$k"
  ```

  A missing file is created. If the file did end with a newline, this leaves an empty line,
  which does no harm.
  Or open the file in Notepad (started as administrator for the admin file) and put the key on
  a line of its own.
- Then, for the admin file only, restrict it in the admin PowerShell:
  `icacls.exe "$env:ProgramData\ssh\administrators_authorized_keys" /inheritance:r /grant "Administrators:F" /grant "SYSTEM:F"`
  (on a non-English Windows use `"*S-1-5-32-544:F"` for Administrators). A new file that
  `Add-Content` has just created needs the `icacls` line too: the file may grant access only to
  Administrators and SYSTEM, otherwise sshd ignores it and the admin account cannot log in with
  the key.
- A Microsoft Entra ID account cannot log in with a key; use a local or domain account.
- Accept the host key once, as the user Hermes runs as, on the Hermes machine:
  `ssh -o StrictHostKeyChecking=accept-new user@host exit` takes it without a question, so it
  also works where no terminal can answer one. The plugin never answers that question itself.
- Test from the Hermes machine: `ssh user@host` must log in without asking for a password.

## 3. DefaultShell

Nothing to change; the plugin detects the shell itself. cmd.exe (the default) and Git-Bash as
sshd's DefaultShell: every step of the flow ran live with them, from Linux and from
`localhost`. Windows PowerShell 5.1 as DefaultShell is partly tested, from Linux only: `add`,
`scan`, `start` (with quotes and special characters in the prompt), `send`, `result`, `stop`
and `remove` ran. Not yet run with it: the `.mcp.json` confirm, permission requests, long
prompts and `localhost`. PowerShell 7 (pwsh) is untested.

## 4. Software on the Windows machine

- **Git for Windows** (gives Git-Bash). The plugin needs it: its scripts run in Git-Bash, and
  Claude Code uses it for its Bash tool.
- **Claude Code from the native installer** (`irm https://claude.ai/install.ps1 | iex` in
  PowerShell, no admin needed), so that `claude.exe` is on the PATH. It is required: a session
  starts `claude.exe` natively, and an npm install (`claude.cmd`) cannot be started that way, so
  `add` refuses a host where it finds no `claude.exe`, only npm's `claude.cmd`.
- **Claude Code logged in once**: the user runs `claude` by hand one time and logs in.

## 5. Hermes on the same Windows machine

Hermes and Claude Code may share one Windows machine: the host is `localhost`.

- The key goes into the same user's file as in step 2.
- Accept the host key once by hand: `ssh -o StrictHostKeyChecking=accept-new localhost exit`
  (no question to answer); the plugin never answers that question.
- If plain `ssh` is not found, set the plugin setting `ssh_command` to
  `["C:/Windows/System32/OpenSSH/ssh.exe"]` (Windows' own ssh client).

## 6. Check with `add`

The user asks you to take the host up: `claude_hosts` `add` (with `confirm` after their yes)
logs in over ssh, detects Windows, finds Git for Windows and the Claude commands, puts the
permission hook files into `~/.local/state/hermes-claude-code-sessions` in the Windows user
profile (`%USERPROFILE%`) and saves the host. What it can report, and the fix:

- `ssh to <host> failed: auth`: the key login fails. Step 2: the right file for the account
  (admin or not), the `icacls` line, test with `ssh user@host`.
- `ssh to <host> failed: unreachable`: sshd not running, the firewall rule missing, the host
  name wrong (step 1), or the host key not yet accepted (the `accept-new` line in step 2).
  With `cannot start ssh`: the ssh program is not found, set `ssh_command` (step 5).
- `ssh to <host> failed: timeout`: no answer; check the network, sshd and the firewall rule.
- Windows machine without Git for Windows: install Git for Windows with its installer (step 4),
  then `add` again. The plugin finds Git only through the installer's registry entry (64- and
  32-bit); a Git from scoop or a portable Git is not found.
- Git for Windows registered, but its `bash.exe` missing (the error names the path): repair or
  reinstall Git for Windows with its installer, then `add` again.
- Claude Code missing on the host (`claude` not found): install it with the native installer
  (step 4); check with `ssh user@host claude --version`.
- `claude` found, but no `claude.exe` on the PATH (only an npm install, `claude.cmd`): install
  Claude Code with the native installer (step 4), then `add` again; the host is not saved until then.
- `warning` that the messenger command does not answer: its test call (`claude -p --model haiku`)
  either ended with an error, most often because Claude Code is not logged in (the user runs
  `claude` by hand once and logs in), or gave no answer within 120 seconds (timeout: a slow
  network or first start). Then `add` again.
- `scan_error`: the host is saved, only the project suggestions are missing; `claude_hosts`
  `scan` tries again. No suggestions at all: the search root is `~/dev` (`%USERPROFILE%\dev`);
  other roots go into `search_roots` in the hosts file, as `C:/...` or `~/...`. A root that is no
  such folder (a UNC root `\\server\share`) is not searched; the answer names it with its reason
  under `skipped_roots`.

## Not supported

- An entry folder is a drive path `C:/...` (or `~/...` in the Windows user profile, `%USERPROFILE%`); UNC folders (`\\server\share`) are not supported.
- `claude_with_*` wrappers are not supported on a Windows host: only `claude` starts there.
- WSL as the target is not supported here; Claude Code inside WSL would be a Linux host of its own.
