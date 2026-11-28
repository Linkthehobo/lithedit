# LithEdit user guide

LithEdit lets you edit local map copies in DEdit, compile them, and fly through the result in the offline viewer.

## Set up

From PowerShell, run:

```powershell
& 'C:\FoM-RE\fomr\lithedit\tools\lithedit.ps1' setup
```

You can use that full path from any folder. The examples below assume PowerShell is open in the LithEdit folder. If your shell blocks local scripts, you can launch this checkout with `powershell -NoProfile -ExecutionPolicy RemoteSigned -File .\tools\lithedit.ps1 setup`.

Setup checks for Visual Studio 2022 Build Tools with Desktop development with C++, CMake, x86 MSVC v143 and x86 MFC, the D3DX NuGet files, and Python 3.10 or newer with the local DAT parser. It builds or updates the tools and the offline viewer, then stages the DEdit project. The first build can take several minutes. Run setup again after updating the code. Save and close the workflow's DEdit window before setup if the editor needs rebuilding.

This checkout uses the local Jupiter source, FoM:R snapshot, and community SDK in their established locations. Setup prints the path of any dependency it needs. The SDK is optional.

## Edit, save, and fly

```powershell
.\tools\lithedit.ps1 list
.\tools\lithedit.ps1 convert TrainingCenter
.\tools\lithedit.ps1 edit fomr/TrainingCenter
# Save in DEdit, then return to PowerShell.
.\tools\lithedit.ps1 go fomr/TrainingCenter
```

- **List** shows converted FoM:R worlds, community SDK worlds from the ER era, and your own worlds, with their status since the last successful compile. Asset changes alone do not change this status.
- **Convert** makes an editable copy of a shipped FoM:R world. Skip conversion when the editable copy already exists and you want to keep working on it. `convert -All` creates missing v85 sources and lists any it kept. Existing sources are protected because they may contain edits. `convert CloneFac -Force` saves a timestamped backup before regenerating the source. Close the affected world in DEdit before forcing conversion.
- **Edit** opens the requested map in DEdit. If more than one source has the same map name, choose a number when prompted or specify `fomr/TrainingCenter`, `sdk/TrainingCenter`, or `user/TrainingCenter`. If prompted to synchronize properties on an imported map, decline to keep its imported values.
- **Go** compiles with Preview, runs the checks, and opens the checked result. The command finishes when you close the viewer. Run `view TrainingCenter -Shipped` to fly the original. Regular `view` uses the latest successful build if available and reports when the editable world has changed since then.
- **Check** reruns the world checks on the latest successful build or on the shipped map when there is no build.
- **Help** is available with `.\tools\lithedit.ps1 -?`.

Use letters, numbers, underscores, and hyphens in map filenames. Save new worlds in `dedit_project\Worlds\user` with an `.lta` or `.ltc` extension. Save new textures and other editable assets in the local project, outside its linked resource folders.

In DEdit's **Nodes** view, expand **Terrain** or **Render-only detail** and choose an X/Z area by its grid coordinates and centre. Right-click the area and choose **Hide Node and Children**, or click its freeze box without holding Shift to freeze the whole area. The same controls restore visibility and selection. Brushes are assigned by their centre and can extend across an area boundary. **Blockers/invisible** holds special main-world brushes, **World models** keeps brushes under their owning objects, and **Objects** groups the remaining objects by class. Run `setup` after updating the workflow tools to compile these sources in their original order.

## Editor

From the LithEdit folder in PowerShell, open an existing user LTA with `.\LithEdit.cmd editor user/andromedatest`. To start a fresh copy, run `.\LithEdit.cmd editor fomr/TrainingCenter`. That opens `Worlds/user/TrainingCenterEdit.lta` and asks before replacing an existing copy. Open `user/TrainingCenterEdit` directly to resume it. For a renamed FoM:R copy, specify its converted original with `editor user/MyCopy -Base TrainingCenter` so saves can validate against it.

The editor opens a checked Preview build. Ctrl+S saves the source, runs the checks, and reopens the viewer at the same camera pose with undo history intact. A blocked save shows the gate message in the window title for five seconds. Closing the viewer with unsaved edits discards those edits and prints a warning in the terminal.

| Action | Keys | Availability |
|---|---|---|
| Fly | Hold right mouse + WASD, Q/E down/up, wheel while held changes speed | Available |
| Select | Left click, Esc clears | Available |
| Focus on selection | F | Available |
| Move up/down one grid step | PgUp / PgDn | Available |
| Grid step smaller / larger | [ / ] (1, 2, 4, 8, 16, 32, 64, 128, 256), shown in the title | Available |
| Undo / redo / save | Ctrl+Z / Ctrl+Y / Ctrl+S | Available |
| Help | F1 | Available |
| Move / rotate / scale handles | W / E / R with right mouse up, then drag to snap to grid | Coming in milestone 2 |
| Drag vertically one grid step at a time | Vertical move handle | Coming in milestone 2 |
| Snap to floor | End | Coming in milestone 2 |
| Duplicate | Ctrl+W, or Alt + drag a handle | Coming in milestone 2 |
| Delete | Delete | Coming in milestone 2 |
| Toggle markers and outlines (game view) | G | Coming in milestone 2 |

## Compile profiles

```powershell
.\tools\lithedit.ps1 compile fomr/Aurelia -Profile Preview
```

| Profile | What it does | Time limit |
| --- | --- | --- |
| Terrain (default) | Compiles geometry without baked lighting. Use for quick terrain checks. | 2 minutes |
| Preview | Bakes lighting with volumetric ambient, shadows and supersampling off. Use for daily editing. | 10 minutes |
| Final | Bakes with volumetric ambient, shadows and supersampling on. Use when reviewing final lighting. | 60 minutes |

Small worlds can finish in seconds. Dense worlds and higher-quality lighting can take minutes. LithEdit prints elapsed time as it works. The native WinPacker logs can help find a failed compile.

## Prepare a handover for FoM:R staff

```powershell
.\tools\lithedit.ps1 handover fomr/TrainingCenter -Profile Preview -Note "Review the revised entrance."
```

Handover defaults to Final and takes an editable FoM:R LTA with a shipped snapshot original. It reuses a current checked build of the requested profile when the build has provenance, or compiles that profile when needed. If the source has been saved since its last successful build or the build failed, run `compile <map> -Profile Final` (or `Preview`) first.

For a user copy, supply its shipped original with `handover user/Copy -Base TrainingCenter`. LithEdit uses that map's converter receipt for the source comparison.

The timestamped folder under `build\handover` contains the DAT under its shipped filename, the LTA, `HANDOVER.md`, `conversion_differences.txt`, and a ZIP with those four files. The report compares saved objects and brushes with a fresh conversion of the shipped DAT when the converter stamp matches. If the stamp differs or is missing, the report gives the combined DAT comparison as a fallback. The appendix lists the full DAT differences, including rebuild artifacts. FoM:R staff need to test the delivered DAT.

## Read the checks and find your files

- **PASS** means the file passed structural checks for the sections the offline engine reads. **WARN** flags unusual data that the gates tolerate. **FAIL** means a build failed a gate or could not be checked. A failed build is kept with its logs for inspection. The last successful build remains the one used by `view`.
- When a matching FoM:R original exists, the build is also compared with it (objects and collision probes). Normally these lines say **INFO**: your edits are supposed to make the map differ, so they never fail a build. `check <map> -Strict` turns them into PASS/FAIL and requires an exact match, which is only useful for proving an unedited reconversion. Full details are in `checks.txt`.
- Editable worlds live in `dedit_project\Worlds\fomr`, `sdk`, and `user`. The links at `dedit_project\Resources`, `Tex`, and `Models` are for reading. Keep saves out of them. **Don't use DEdit's texture tools that convert or export a texture (8-bit/PCX conversion, TGA export) on textures under those links**: they would write a file next to the texture, in the read-only snapshot or SDK folder. LithEdit's DEdit refuses those writes and reports a failure.
- Each compile writes its DAT under `build\logs\<map>\<timestamp>\Worlds`. The DAT has a LithEdit-prefixed name so the offline viewer can distinguish it from the shipped world. Keep it with its logs when sharing it for review. Console, comparison, packer and viewer logs sit in the timestamped folder. Forced conversions put the previous source there as `<map>.backup.lta`.
- Reconstructed maps can have stretched textures and missing or changed collision and world models. Check your changes in the viewer and send edited maps to FoM:R staff only. Keep edited files outside the game install and the asset snapshot.
