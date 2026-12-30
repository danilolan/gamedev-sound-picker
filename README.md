# Sound Picker

A local web page to hear sound packs fast and pick the clips for each sound your game needs. It is a development tool: nothing of it goes into the game.

## Quick start

Needs Python 3.10+, nothing else to install.

```bash
git clone https://github.com/danilolan/gamedev-sound-picker.git
cd gamedev-sound-picker
python server.py
```

Open http://localhost:8794. On Windows you can double-click `start.cmd`. With no project of yours around, it opens `example/`, with three small clips and one sound need.

## Use it on your game

Put a `devtools.json` at the root of your project (copy `example/devtools.json`) and run the tool from inside it, or point to it:

```bash
GAME_PROJECT=/path/to/your/game python server.py
```

In PowerShell: `$env:GAME_PROJECT="C:\path\to\game"; python server.py`

The `sound` section:

| Key | What it is |
|---|---|
| `port` | port of the page |
| `needs` | folder with one JSON file per sound need (see `example/docs/audio/needs/`) |
| `loopRecipes` | folder for loop recipes |
| `gameAudio`, `madeLoops`, `usageRoot` | where the game's clips, the made loops and the files that use them are |
| `libraries` | sound packs outside the project: `{"name": "folder"}` |
| `imports` | where sounds brought in from outside go (default `art/sounds`) |
| `downloads` | where to look for new sounds (default your Downloads folder) |

`unityProject` (top level) is the folder that holds `Assets/`; use `.` if it is the root.

## One system at a time (optional)

Copy `ui/screen.example.json` to `ui/screen.json` to show only some areas or needs, and `ui/uses.example.json` to `ui/uses.json` to describe what each sound is for. Both are ignored by git.

## Keys

Up/down play the next clip, Space play/stop, left/right seek, Enter add, F add the whole family, S star, L loop, A hear what plays now, / search, Ctrl+Enter save and next.

## Tests

```bash
python -m unittest discover -s tests
```
