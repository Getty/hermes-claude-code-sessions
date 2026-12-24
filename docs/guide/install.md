# Installation and settings

The short version is in the [README](../../README.md#install). This page has the details.

## What the install does

```
hermes plugins install Getty/hermes-claude-code-sessions/claude_code_sessions
```

The plugin lives in the subfolder `claude_code_sessions` of the repository. Hermes installs it under the
name from its manifest, `claude-code-sessions`: into `plugins/claude-code-sessions` in the profile's Hermes
home, whatever the folder in the repository is called.

In a fresh Hermes home, Hermes first prepares its own Python runtime ("Preparing the isolated Hermes
runtime"), which takes some hundred megabytes. The plugin itself needs nothing Hermes does not bring
(the standard library and `ruamel.yaml`).

## The security scan

Hermes scans every plugin before installing it. Hermes 1.0.7 rates this plugin **safe**; it then prints
neither the verdict nor the findings and goes on.

The findings behind that verdict, none above medium:

- medium: the ssh calls through `subprocess` (`python_subprocess`), escape-sequence patterns
  (`hex_encoded_string`, `unicode_escape_chain`), and in the skill's Windows guide the key files it names
  (`ssh_backdoor`), the `ssh-keygen` step (`ssh_keygen`) and the mention of an npm install
  (`unpinned_npm_install`)
- low: further string patterns, and mentions of `CLAUDE.md` and Claude Code's settings files

Should another Hermes version rate the plugin CAUTION, Hermes shows the findings and asks
`Install anyway? Only continue if you trust the source. [y/N]`: answer `y` after reading them, or pass
`--force` where no terminal can ask. A DANGEROUS verdict is always blocked.

## Enabling

In a terminal Hermes asks `Enable 'claude-code-sessions' now? [y/N]`; `--enable` answers yes in advance.
Without a terminal the plugin is installed but not enabled. Enabling it later:

```
hermes plugins enable claude-code-sessions
```

This adds the plugin to `plugins.enabled` in the profile's `config.yaml`. You can also write it there
yourself; add to what is there, since a second `plugins:` or `enabled:` key makes the file unreadable:

```yaml
plugins:
  enabled:
    - claude-code-sessions
```

Restart Hermes afterwards. The Sessions page has a switch of its own, see
[Sessions page](sessions-page.md#switching-it-on).

## The ssh command

`ssh_command` is the ssh program and its fixed arguments as a list, default `["ssh"]`. Change it with:

```
hermes plugins config claude-code-sessions
```

An example is Windows' own OpenSSH, `["C:/Windows/System32/OpenSSH/ssh.exe"]`.

The plugin uses the keys or the agent from your normal ssh configuration, runs ssh with `BatchMode=yes`
(ssh never asks for a password) and stores no credentials.

## The page's name

`page_title` names the [Sessions page](sessions-page.md) in the sidebar and in its heading, default
`Claude Code Sessions`, at most 40 characters. Change it with the same command or in the plugin's settings in
Hermes Desktop; no restart is needed.

## Let sessions wake the conversation

By default, late replies, finished sessions and doubtful permission requests wait in the inbox, which Hermes
reads with `claude_inbox`. They can appear by themselves in the conversation the work came from instead, if
it is still open and you allow it in `config.yaml`; whatever cannot be delivered there waits in the inbox. A
doubtful permission request is kept in the inbox either way, until it is answered.

```yaml
plugins:
  entries:
    claude-code-sessions:
      allow_gateway_injection: true
```

## What a host needs

- Claude Code with `claude --bg` and `claude agents`: tried with 2.1.339 on Linux and 2.1.340 on a Windows
  test machine.
- Linux: bash, and bash, zsh or sh as the ssh user's login shell. `claude_hosts add` refuses a host where it
  is fish, tcsh or another shell that changes the command line.
- Windows: the OpenSSH Server, Git for Windows and `claude.exe` from the native installer, see
  [Windows host](windows-host.md).

The plugin puts a small permission hook script on the host, under
`~/.local/state/hermes-claude-code-sessions`; nothing else is installed there.

## Hosts and entries

An **entry** is a project folder on a host with a name and a description. Hosts and entries are kept in
`<HERMES_HOME>/claude-code-sessions.yaml`. The plugin reads the file anew on every call, so you may edit it
by hand; an invalid file is refused, never guessed at.

```yaml
hosts:
  myserver:
    search_roots: [~/dev, ~/projects]
    commands: [claude]
entries:
  webshop:
    host: myserver
    path: ~/dev/webshop
    description: The web shop, Django
    permission_mode: auto     # Claude Code's permission mode; auto is the default
    model: sonnet             # optional
```

Taking up a host, or a scan of it later, looks for folders with a `CLAUDE.md`, up to three levels below the
host's `search_roots` (default `~/dev`); either is cut off after 5 minutes. A scan suggests at most 25
folders, alphabetically; name a part of the folder name to narrow them ("scan myserver for shop", the tool's
`project`). An entry is a convenience: a session also starts in a folder you name.

## Moving from the old name

Earlier builds of the plugin were called `claude_code_sessions` and installed into
`plugins/claude_code_sessions`. An install under that name is moved by hand: plugin folder,
`plugins.enabled`, `plugins.entries.claude_code_sessions` and the Desktop switch. The steps, for PowerShell
and in German, are in [windows-acceptance.md](../windows-acceptance.md), section 6.5.

The hosts file `<HERMES_HOME>/claude-code-sessions.yaml` stays where it is. What the plugin keeps of its
sessions (its state) it copies over by itself on its first load under the new name, as long as the new name
has none yet; the old copy is left alone.
