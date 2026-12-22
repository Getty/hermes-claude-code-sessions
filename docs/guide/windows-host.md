# Windows host

A Windows machine can be a host too, also the one Hermes runs on (host `localhost`). You set it up yourself,
in an administrator PowerShell; Hermes runs no admin command.

This page is the overview. The full guide with every command is the one Hermes walks you through:
[windows-host.md of the plugin's skill](../../claude_code_sessions/skills/claude-code-sessions/references/windows-host.md).
Or ask Hermes: "Help me set up my Windows machine as a host for Claude Code sessions."

## 1. OpenSSH Server

Add the optional feature "OpenSSH Server", then:

```powershell
Start-Service sshd
Set-Service -Name sshd -StartupType Automatic
```

The firewall rule `OpenSSH-Server-In-TCP` must be enabled.

## 2. Key login

1. Without a key pair, run `ssh-keygen -t ed25519` on the Hermes machine (the Windows machine itself for
   `localhost`).
2. Put the public key into the right file on the Windows machine:
   - for an account in the Administrators group: `C:\ProgramData\ssh\administrators_authorized_keys`. Once
     the key is in, restrict the file (a new one too) to Administrators and SYSTEM with `icacls`.
   - for any other account: `%USERPROFILE%\.ssh\authorized_keys`

   The file may end without a final newline: put the key on a line of its own, never glued onto the last one.
3. Accept the host key once: `ssh -o StrictHostKeyChecking=accept-new user@host exit`.

A key with a passphrase needs ssh-agent holding it, since the plugin runs ssh with `BatchMode=yes`. On Windows
that service is disabled by default. In an administrator PowerShell:

```powershell
Get-Service ssh-agent | Set-Service -StartupType Automatic
Start-Service ssh-agent
```

Then run `ssh-add` as the user Hermes runs as.

## 3. The ssh shell

sshd's `DefaultShell` stays as it is; the plugin detects it.

- cmd.exe (the default) and Git-Bash: every step of the flow ran live, from Linux and from `localhost`.
- Windows PowerShell 5.1 is partly tested, from Linux: `add`, `scan`, `start`, `send`, `result`, `stop` and
  `remove` ran. The `.mcp.json` confirm, permission requests, long prompts and `localhost` were not yet run
  with it.
- PowerShell 7 (pwsh) is untested.

## 4. Git and Claude Code

- Git for Windows: the plugin's scripts run in its Git-Bash.
- Claude Code from the native installer (`claude.exe`), run once by hand to log in. `claude.exe` is required:
  an npm install (`claude.cmd`) cannot be started natively, and `add` refuses a host that has only that.

## 5. Take it up

Ask Hermes to take the host up. `claude_hosts` `add` checks all of this and says what is missing.

## Not supported

UNC folders (`\\server\share`) as entries, `claude_with_*` wrappers, and WSL.
