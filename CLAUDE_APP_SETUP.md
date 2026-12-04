# Let the JARVIS page in the Claude app use the laptop

The JARVIS page in the Claude app has a **Computer** button and a **Phone** panel. They hand tasks
("open Spotify", "text Mum I'm on my way") to the JARVIS running on this laptop through a small local
server called `jarvis`. The page declares it as `host:jarvis`.

The server has no powers of its own. Each task goes to the running JARVIS, which handles it exactly as
if you'd typed it into the HUD:

- JARVIS's safety rules apply in full (`jarvis/policy.py`). Sending, deleting, PowerShell, buying and
  anything else risky are **asked on the laptop**, by voice or on the HUD, and the question ends with
  "(asked from the Claude app)". Money and passwords are still refused.
- The taint rule still applies. Once a task has read the screen, an email or a web page, JARVIS won't
  send or delete in that same task.
- If JARVIS isn't running, `status` says so and `run_task` does nothing.
- The server never reads `settings.cfg` and never touches Schoology.
- `list_contacts` gives the page contact **names** only, never numbers or emails.

## Add it to the Claude app (one time)

1. Quit the Claude app completely (right-click its tray icon, then Quit).
2. Open the Claude app's config file. In the Claude app this is **Settings > Developer > Edit Config**.
   On this laptop the file is
   `%LOCALAPPDATA%\Packages\Claude_pzs8sxrjxfjjc\LocalCache\Roaming\Claude\claude_desktop_config.json`.
   A non-Store install keeps it at `%APPDATA%\Claude\claude_desktop_config.json`.
3. Inside `"mcpServers": { ... }`, add this entry next to any that are already there, such as
   `jarvis-school`. Put a comma between entries.

```json
"jarvis": {
  "command": "C:\\Users\\you\\Projects\\JARVIS\\.venv\\Scripts\\python.exe",
  "args": ["-m", "jarvis.laptop_mcp"],
  "env": { "PYTHONPATH": "C:\\Users\\you\\Projects\\JARVIS" }
}
```

   If the file has no `mcpServers` yet, the whole file can be:

```json
{
  "mcpServers": {
    "jarvis": {
      "command": "C:\\Users\\you\\Projects\\JARVIS\\.venv\\Scripts\\python.exe",
      "args": ["-m", "jarvis.laptop_mcp"],
      "env": { "PYTHONPATH": "C:\\Users\\you\\Projects\\JARVIS" }
    }
  }
}
```

4. Start the Claude app again, then start JARVIS (**Start JARVIS**).

## Check it

From the JARVIS folder:

```powershell
.venv\Scripts\python.exe -m jarvis.laptop_mcp --status
```

It prints "JARVIS is running on the laptop." while JARVIS is up, and otherwise says it isn't running.
`--task "open Notepad"` sends a real task the same way the page does.

## Contact names in the Phone panel (optional)

Phone Link keeps the contacts it syncs from your phone in an encrypted database that only Phone Link
can open, and JARVIS doesn't break into it. To get name suggestions in the Phone panel's **To** box,
export your contacts from your phone as a `.vcf` file (Android: Contacts > Settings > Export; iPhone:
select contacts > Share). Then save it on the laptop as `C:\Users\you\.jarvis\contacts.vcf`.

Only the names go to the page, never numbers or emails. Texts still go through `run_task`, and
JARVIS asks on the laptop before sending. Without the file, the panel still works: type the name, and
Phone Link finds the number. Check it with `.venv\Scripts\python.exe -m jarvis.laptop_mcp --contacts`
(this prints how many names, not the names).

## The contract (for the page)

| Tool | Input | Returns |
|---|---|---|
| `status` | `{}` | `{online: bool, busy: bool, summary: string}` |
| `run_task` | `{task: string}` (plain English, up to 500 characters) | `{ok: bool, summary: string}` once the task is done, declined or refused |
| `list_contacts` | `{}` | `{contacts: [{name: string}]}`: names only, sorted, at most 1000. When there are none it adds a plain `note` saying why |

- `ok` is false when the task was declined on the laptop, refused by the safety rules, or couldn't run
  (JARVIS not running, no internet, already busy).
- `summary` is always plain text.
- JARVIS handles one request at a time. While it is answering a voice request, `run_task` returns
  `ok: false` with "busy".
- A task can take a while, for example while JARVIS waits for your yes. The server sends progress
  every 10 seconds and waits up to 10 minutes (`JARVIS_TASK_TIMEOUT`, in seconds). If it gives up
  first, the task still finishes on the laptop.
