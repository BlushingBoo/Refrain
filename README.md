# Refrain

A library indexer and mass editing tool for ProPresenter.

Refrain finds songs in a ProPresenter library and corrects lyric text in bulk.

It targets ProPresenter 21.4, which still stores each song as its own file. It also reads older `.pro6`, `.pro5`, and `.pro4` libraries.

## What it does

- Indexes `.pro` protobuf songs and older XML song files.
- Searches titles and lyrics even when diacritics are missing or symbols are mixed into the words.
- Highlights the matching text in the result list and in the song.
- Previews mass corrections before writing them. Corrections can trim each line, modernize Romanian `ş`/`ţ` to `ș`/`ț`, tidy `/:` and `:/` repetition marks, or use ordinary find-and-replace and regular expressions.
- Double-click a song to show its file in Explorer.
- Adds the existing library song to a playlist with **Add selected song** when ProPresenter Network is on. Dropping the `.pro` file onto ProPresenter imports it again, including its media.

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

The executable is written to `dist\ProPresenterLibrary.exe`.

## Before editing songs

Close ProPresenter before mass corrections, then open it again so it reloads the files. Each changed file is copied to `%LOCALAPPDATA%\ProPresenterLibrary\backups` first.

If ProPresenter is open, turn on the network API in ProPresenter Settings and leave the port at 50001. Refrain then adds the song already in the library. It does not rewrite playlist files.

This project is not affiliated with Renewed Vision. Keep a backup of the library before the first mass edit.
