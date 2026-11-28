# LithEdit

Offline living map editor for FoM:R (Face of Mankind: Fall of the Dominion) on the LithTech Jupiter Ex engine.
Guides: [user guide](docs/USER_GUIDE.md), [agent guide](docs/AGENT_GUIDE.md).

**Status: maintenance mode.** Bug fixes only. Not supported; issues are off. Security reports: see [SECURITY.md](SECURITY.md). Back up your maps with `tools/backup_maps.ps1`.

Engine patches live on branch `lithedit` in `C:\Tools\lithtech\jupiter-src\repo`. No game files in this repo.

## What you need on another machine

The scripts expect these folders at fixed paths. Nothing here ships game files; bring your own.

- Engine fork: GitHub [`Linkthehobo/lithtech-jupiter-lithedit`](https://github.com/Linkthehobo/lithtech-jupiter-lithedit), branch `lithedit`,
  commit `adbbe59`, checked out at `C:\Tools\lithtech\jupiter-src\repo`.
- D3DX: Microsoft.DXSDK.D3DX 9.29.952.8 from NuGet, extracted to `C:\Tools\lithtech\deps\d3dx\pkg`.
- `.dat` parser (converter only): `leoschur/blender-lithtech-dat-import`, cloned to
  `C:\Tools\lithtech\blender-dat-import\blender-lithtech-dat-import`.
- `mapedit` (converter only): `fomworld.py` and `schema.json` in `C:\FoM-RE\fomr\mapedit`. Not in this repo.
- Your own FoM:R `Resources` folder, copied to `C:\FoM-RE\fomr\samples\live_2026-11-18\Resources`.
- Optional: the community tools SDK in `C:\FoM-RE\fom_tools_sdk` (SDK worlds only). Never run its tools.

## The editor

LithEdit is an Unreal-style editor running inside the engine viewer. It has a Move/Rotate/Scale gizmo, an Outliner,
a Details panel, a Content Browser with thumbnails, a Texture Browser and a Validate message log.

```powershell
& .\LithEdit.cmd editor user/<map>     # edit a copy under dedit_project/Worlds/user
& .\LithEdit.cmd editor fomr/<map>     # make an editable copy of a converted FoM:R map
```

The `.lta` source is the only truth, and the Python session in `tools/edit_*.py` is its only writer. Ctrl+S runs
the source gates, compiles and reloads the world in place. Every save first keeps a timestamped backup in
`build/editor-backups/<map>/`. The [user guide](docs/USER_GUIDE.md) lists the controls.

## Agent editing

Claude Code and Codex can use the editor through a local MCP server (`tools/agent_server.py`, stdio only). It works
on its own map when the editor is closed, and it joins the open editor through a local named pipe when it is open.
Agent edits are undoable steps that agents cannot use to undo yours. Agents see the map through drawn views, or
through real viewer captures when the editor is open. See the [agent guide](docs/AGENT_GUIDE.md).

## Build

The engine checkout is C:\Tools\lithtech\jupiter-src\repo on branch
lithedit, remote mine (GitHub Linkthehobo/lithtech-jupiter-lithedit).
The build pins engine commit adbbe59. Run tools/build_engine.ps1 using
Visual Studio 2022 Build Tools and its bundled CMake, targeting -A Win32.

## Tests

```powershell
python -m venv .venv; .venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest -q -p no:cacheprovider --basetemp build/pytest
```

## One-command workflow

Run `./tools/lithedit.ps1 setup`, then `./tools/lithedit.ps1 list`. Use
`./tools/lithedit.ps1 edit fomr/TrainingCenter` to open the converted world in
DEdit. After saving, `./tools/lithedit.ps1 go fomr/TrainingCenter` compiles,
checks and opens it in the offline viewer.

Run `./tools/lithedit.ps1 -?` for all commands. See the [user guide](docs/USER_GUIDE.md)
for conversion, lighting profiles and where to find compiled maps and logs.

## DEdit and PreProcessor

Run these commands from the LithEdit repository in PowerShell.

```powershell
.\tools\build_tools.ps1
$project = .\tools\setup_dedit_project.ps1
$bin = Join-Path $PWD 'build\tools\RelWithDebInfo'
Start-Process "$bin\DEdit.exe" -WorkingDirectory (Split-Path $project) -ArgumentList ('"{0}"' -f $project)
```

The project contains its own `Worlds` folder and the staged LithEdit `Object.lto` next to `LithEdit.dep`.
`Resources` links to the snapshot-backed `run\assets` tree. Use that junction for reads and save
new assets in the project outside it. A Windows junction does not enforce read-only access.
DEdit previews through Windows DirectDraw/Direct3D and stores preferences in the current user's
`Software\LithTech Inc.\Jupiter\DEdit` registry key. Its processor is
`packers\PreProcessor.dll`, hosted by `winpacker.exe`.

Generate the synthetic proof source and texture in a fresh project.

```powershell
python -I tools/make_dedit_room.py dedit_project/Worlds/LithEditRoomTextured.lta --texture dedit_project/LithEditRoom.dtx
```

Open the room in the Worlds tab. Use **File → Save** and **Process World**, or run the same
processor from PowerShell with an isolated output root.

```powershell
$root = $PWD.Path
$proof = Join-Path $root 'build\tools\proof'
New-Item -ItemType Directory -Force "$proof\Worlds" | Out-Null
Copy-Item dedit_project/LithEditRoom.dtx $proof
$pack = '-file "{0}\dedit_project\Worlds\LithEditRoomSaved.lta" -ProjectPath "{0}\dedit_project" -OutFile "{1}\Worlds\LithEditRoomSaved.dat" -SkipPropDlg -NoPauseWhenDone -LogToFile true -ErrorLog true' -f $root,$proof
Start-Process "$bin\winpacker.exe" -WorkingDirectory $bin -ArgumentList $pack -Wait
@"
position 0 -16 -72
forward 0.35 -0.1 1
up 0 1 0
half_size 0.9 0.55
screen 1280 800
"@ | Set-Content "$proof\room.camera.txt" -Encoding ascii
.\tools\run_world.ps1 -World LithEditRoomSaved -WorldRoot $proof -CamFile "$proof\room.camera.txt" -Shot "$proof\room-saved.bmp"
```

## Community SDK terrain

Stage editable SDK-derived worlds alongside the snapshot resources. Close DEdit before staging
a newly built `Object.lto`. In the Worlds tab, choose `Worlds/sdk` and open a world. Decline the
property sync prompt if you want to preserve the imported property lists.

```powershell
$sdk = 'C:/FoM-RE/fom_tools_sdk/TOOLS_FOM/Resources'
.\tools\setup_dedit_project.ps1 -SdkResources $sdk
cmd /c tools\build_lta_info.cmd
python -I tools/inspect_sdk_worlds.py "$sdk/Worlds"
.\tools\process_sdk_worlds.ps1
```

The decoder links Jupiter objects from the native tools build. The batch uses our WinPacker and
PreProcessor and preserves the SDK coordinate frame. The default Terrain profile skips lighting.
For a lit iteration, run `.\tools\process_sdk_worlds.ps1 -Map Aurelia -Profile Preview`. Preview
disables volumetric ambient, shadows and supersampling. Final enables all three and allows up to
one hour per map. Each profile writes to its own directory under `build/sdk`.
The SDK model junction and snapshot resource junctions are for reads.
Keep edits and new assets in local project directories. Never run tools shipped in the SDK.

Regenerate the stub declarations when updating the FoM:R schema or the SDK class overlay.

```powershell
python -I tools/gen_stub_classes.py ../mapedit/schema.json game/server/stub_classes.gen.inc --extra-schema game/server/sdk_stub_schema.json
.\tools\build_engine.ps1
```

## FoM:R snapshot worlds

Generate editable LTA sources from the v85 maps in the offline snapshot. The converter loads
the local Kaitai parser from C:/Tools/lithtech/blender-dat-import and the sibling mapedit/fomworld.py.
With no map names it converts the full v85 set. Existing LTA files are kept unless you pass --replace.

```powershell
python -I tools/convert_fomr_world.py ceresdelta keplersdome
.\tools\process_sdk_worlds.ps1 -Source Fomr -Map ceresdelta
python -I checks/jupiter_render_gate.py build/fomr-converter/terrain/Worlds/FOMR_ceresdelta.dat
```

Reopen the project if DEdit was already running. Open Worlds/fomr and decline property synchronization
to keep the imported property list.
The converter rebuilds BSP faces and derives texture coordinates from render triangles. It uses render
triangles when it cannot match a BSP face. The LTA contains object property values and supported flags.
With the updated LithEdit tools, the 24 top-level maps round-trip their object sections byte for byte with centering disabled. Decline DEdit property synchronization to preserve the imported schema. Use `tools/check_world.ps1 -Against` to verify a repack against its source DAT.
The terrain profile leaves the lighting bake to a separate pass. The DAT contains compiled faces, so the LTA uses new brush groups.

## Licence

GPL-2.0-or-later (see LICENSE). Builds on what [jsj2008/lithtech](https://github.com/jsj2008/lithtech) calls the apparent GPL release of
LithTech Jupiter Ex. No game assets are included.
