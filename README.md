# Refrain

A library indexer and mass editing tool for ProPresenter.

Refrain finds songs in a ProPresenter library and corrects lyric text in bulk.

Download the Windows build: [Refrain.exe](https://github.com/BlushingBoo/Refrain/releases/latest/download/Refrain.exe)

It targets ProPresenter 21.4, which still stores each song as its own file. It also reads older `.pro6`, `.pro5`, and `.pro4` libraries.

## What it does

- Indexes `.pro` protobuf songs and older XML song files.
- Searches titles and lyrics even when diacritics are missing or symbols are mixed into the words.
- Ranks the results with a Title priority slider. Move it toward Titles to put title matches first, or toward Lyrics to let lyric matches rise.
- Highlights the matching text in the result list and in the song.
- Previews mass corrections before writing them, with a progress bar while songs are checked and saved. Corrections can trim each line, modernize Romanian `ş`/`ţ` to `ș`/`ț`, tidy `/:` and `:/` repetition marks, fix punctuation spacing, or use ordinary find-and-replace and regular expressions.
- Double-click a song to show its file in Explorer.
- Drag a song onto a ProPresenter playlist. If ProPresenter asks about files that already exist, choose Use Existing.
- **Add selected song** places the library song on the chosen playlist while ProPresenter is open and Network is on.
- The playlist list shows the songs already on the selected playlist.

## Run from source

```powershell
python -m pip install -r requirements.txt
python -m pplib
```

The default folders are `Documents\ProPresenter\Libraries` and `Documents\ProPresenter\Playlists`. Use **Open library** if the library lives somewhere else.

To try the included sample library:

```powershell
python -m pplib --sample "$env:TEMP\ProPresenterSample"
```

## Build the Windows executable

```powershell
powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
```

The executable is written to `dist\Refrain.exe`.

The window opens while the library is scanned. Later launches reuse a cache of songs that have not changed.

## Before editing songs

Close ProPresenter before mass corrections, then open it again so it reloads the files. Each changed file is copied to `%LOCALAPPDATA%\ProPresenterLibrary\backups` first.

If ProPresenter is open, turn on the network API in ProPresenter Settings. Refrain reads the port from ProPresenter's preferences. If that file cannot be read, set the API port in Refrain; that value is remembered for the next launch. Dragging a song file onto a playlist still works, and ProPresenter may ask to use the existing presentation and media.

This project is not affiliated with Renewed Vision. Keep a backup of the library before the first mass edit.
