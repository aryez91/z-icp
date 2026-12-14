# Z-ICP: ICP Align for ZBrush

<img src="docs/palette.png" alt="The Z-ICP palette in ZBrush" align="right" width="200">

Align 3D scans inside ZBrush. Z-ICP adds a **ZPlugin > Z-ICP** palette that lines up
one SubTool onto another with picked point pairs, automatic global registration, and ICP
refinement, and can fuse the aligned scans into one watertight mesh. It is made for 3D scans
and photogrammetry meshes, and works on the dense meshes those produce.

Features:

- **Point pairs**: pick three or more matching landmarks on both scans, in a separate 3D
  window (one Shift+click per point) or with ZBrush's action line.
- **Auto Align**: finds the pose without any picked points (FPFH + RANSAC).
- **ICP Refine**: trimmed point-to-plane ICP, optionally with scale, ignoring masked areas.
- **Masking**: mask the bad parts of a scan (noise, floor or stand pieces, patches one
  scanner captured poorly) and Z-ICP aligns on the clean surface.
- **Merge**: screened Poisson fusion of several aligned SubTools into a new SubTool.
- Only vertex positions are changed, so topology, polypaint, masks and SubTool names survive.
- **Restore Source** undoes the last alignments (20 levels), without keeping copies of your scans.

![Z-ICP in action: set Target and Source, pick point pairs in the 3D view, Points + ICP](docs/demo.gif)

## Requirements

- **Windows** (the installer and helper scripts are `.bat` files).
- **ZBrush 2026 or 2027**, which have Python scripting. For **ZBrush 2021 to 2025** use
  [Z-ICP Legacy](#zbrush-2021-to-2025-z-icp-legacy) (a ZScript version, test stage).
- **No Python of your own needed.** Z-ICP brings its own: `install.bat` downloads Python
  3.12.10 from python.org's official package (about 15 MB, checked against a fixed checksum)
  into `server\python`, and builds numpy, scipy and open3d at fixed, tested versions from it.
  Any Python you already have (any version, or none) is never used or changed, nothing is
  installed for Windows and PATH stays as it is. ZBrush's own Python has no numpy, so this
  runs the alignment server.
- An internet connection while `install.bat` runs, and about 1 GB of disk for that
  environment, plus room for exports of your scans.

## Video tutorial

Setup and a full walkthrough, from install to an aligned scan:

[![Z-ICP setup and usage tutorial on YouTube](https://img.youtube.com/vi/hLVz1aMV-5w/hqdefault.jpg)](https://youtu.be/hLVz1aMV-5w)

## Install

1. Download this repository (green **Code** button > **Download ZIP**, or `git clone`) and
   unpack it somewhere permanent, for example `D:\Tools\Z-ICP`. Avoid `Program Files`:
   Z-ICP writes its Python environment, settings and logs into its own folder, and Windows
   blocks that there without admin rights.
2. Double-click **`install.bat`**. It:
   - sets up Z-ICP's own Python 3.12 in `server\python` (downloaded once) and builds a
     Python environment in `server\.venv` with numpy, scipy and open3d,
   - writes `config.json` (which Python the plugin should start the server with),
   - runs `enable_autoload.bat`, which adds the `plugin` folder to the user environment
     variable `ZBRUSH_PLUGIN_PATH` so ZBrush 2026+ loads the plugin at startup,
   - writes the ZScript for [Z-ICP Legacy](#zbrush-2021-to-2025-z-icp-legacy) (ZBrush 2021 to 2025).
3. Close ZBrush completely and start it again. The tools are in **ZPlugin > Z-ICP**. Nothing
   to load by hand.

To load it by hand anyway: **ZScript > Python Scripting > Load**, pick `plugin\z_icp.py`.

The alignment server starts by itself the first time you align, and keeps running in the
background (localhost only) and stops by itself a few seconds after ZBrush closes.
**Stop Server** in the palette or `stop_server.bat` ends it sooner.

### Update

No need to reinstall. In ZBrush press **Stop Server** and close ZBrush, then unzip the new
version over your existing folder and let it replace the files. Your Python environment
(`server\python`, `server\.venv`), `config.json` and `work\` are not in the zip, so they stay. Run `install.bat`
again only when the release notes say the requirements changed, or, for Z-ICP Legacy, when
they say the Legacy ZScript changed: then run `install.bat`, load
`legacy\build\ZIcpLegacy.txt` again in ZBrush, and rerun `copy_to_zbrush.bat` if you use it.

### Uninstall

Run `disable_autoload.bat` (it removes only the Z-ICP folder from `ZBRUSH_PLUGIN_PATH`),
then delete the folder (Z-ICP's own Python is inside it, so it goes too). Z-ICP Legacy: also delete `ZIcpLegacy.zsc` and `ZIcpLegacy.txt` from
the `ZPlugs64` folders `copy_to_zbrush.bat` copied them to.

## Quick start

1. Append both scans as SubTools of one tool, enter Edit mode, unhide everything.
2. Select the scan that should move and press **Set Source**; select the reference and press
   **Set Target**.
3. Press **Auto Align**. If the result is the wrong way round, press **Next Candidate**.
   If Auto Align cannot find it, use point pairs (below).
4. Press **ICP Refine** for a tight fit. **Restore Source** steps back.

The palette is laid out in the order you use it: **1** pick Source and Target, then **2a**
Auto Align when both scans have the same size, or **2b** point pairs when the sizes differ,
**3** fine-tune with ICP, **4** merge if you want one mesh. After each step the note bar at the
top of ZBrush says what to do next.

## ZBrush 2021 to 2025: Z-ICP Legacy

ZBrush before 2026 has no Python, so these versions get **Z-ICP Legacy**, a ZScript plugin
with the same alignment. **Test stage:** please report how it works in your ZBrush version.

Install (Z-ICP's own Python, as above; nothing else to install):

1. Unpack Z-ICP somewhere permanent (not `Program Files`) and run **`install.bat`**.
2. In ZBrush: **ZScript > Load** > `legacy\build\ZIcpLegacy.txt` (this also compiles it).
   `install.bat` prints this file's full path at the end; you can paste it into the file name
   box. It must be the one in the `build` folder: that is the copy with your folder filled in.
3. Run **`legacy\copy_to_zbrush.bat`** so it loads at every start, then restart ZBrush. It lists
   the ZBrush versions it finds; pick one, several or all.

The tools are in **ZPlugin > Z-ICP Legacy**. If you move the Z-ICP folder, repeat all three steps.

Use it like the [Quick start](#quick-start) above. It has the same tools as the 2026 version
except **Merge**. Good to know:

- If the plugin says the helper did not start, run `legacy\start_helper.bat` and press the
  button again.
- **Something does not load?** Double-click `diagnose.bat`: it opens `diagnose.txt`, which shows
  whether numpy, scipy and open3d load, and the exact error if not. Send it with a report.
- **"The 3D view could not open: open3d ..."**: the message names the Python in use. If it is
  not `server\.venv` in your Z-ICP folder, an old helper was still running: close ZBrush, run
  `install.bat` (it stops old helpers), start ZBrush. If it mentions a DLL, install the
  [Visual C++ Redistributable (x64)](https://aka.ms/vs/17/release/vc_redist.x64.exe).
  If open3d cannot run on the PC at all (for example a Xeon 5500/5600 without AVX), Pick In
  3D View opens in the web browser by itself; only Merge needs open3d.
- **"Unable to Save File ... @@LEGACY_DIR@@"** (1.3.2 and older): ZBrush loaded the template
  `legacy\ZIcpLegacy.template.txt` instead of the plugin. Load `legacy\build\ZIcpLegacy.txt`
  and restart ZBrush. 1.3.3 and newer remove the template from that list and warn instead.
- Full result reports are in `work\legacy\report.txt`, the log in `work\legacy\helper.log`.

## Ignore noisy or bad areas: masking

Two scans of the same object never match everywhere. One has scan noise, holes filled with
blobs, bits of the floor, turntable or stand, or areas its method handles badly (thin parts,
hair, shiny or dark surfaces in photogrammetry). Those areas pull the fit off. Mask them in
ZBrush (Ctrl+paint) on the Source, the Target or both, and leave **Ignore Masked** on (it is
on by default):

- **Auto Align**, **ICP Refine** and the ICP part of **Points + ICP** then match only the
  unmasked surface, and the whole Source still moves as one piece.
- **Merge** leaves masked areas out, a quick way to cut away bad patches.
- Point pairs are not affected: pick them anywhere, masked or not.
- The result message says how many points were ignored on each scan.

Masks travel with **Binary Export** (on by default). With OBJ export a SubTool needs polypaint
for its mask to come along.

## Use in detail

Both scans must be SubTools of the same tool, in Edit mode, with nothing hidden.

1. Select the scan that should move, press **Set Source**. Select the reference, **Set Target**.
2. Pick three or more matching landmarks, spread out and not in one line, in the same order
   on both scans. Either way:
   - **Pick In 3D View** (quickest): opens both scans side by side in their own window
     (Source left in orange, Target right in grey, both shown at the same size whatever their
     real scale). Shift+click a spot on the Source, then the same spot on the Target, and
     repeat. Or pick several spots on one scan first, then the same ones on the other in the
     same order. Each pair gets one number and one color on both scans, so you can see which
     points belong together. Shift+right-click or Ctrl+Z removes the last pick. `S` or the
     Shaded/Points button switches between shaded surfaces and points, `R` resets the view,
     `+`/`-` change the point size. Press **Done** (or close the window) and the pairs are
     stored. The window can open behind ZBrush; check the taskbar for the Z-ICP icon. To use
     your own icon, replace `server\z-icp.ico`.
     On PCs where open3d cannot run (older CPUs without AVX, some virtual machines) the same
     view opens in your **web browser** instead, with the same numbers and colors: pick the
     same way, then press **Done** (or close the tab). The window needs a graphics card with
     Vulkan (open3d 0.20) or OpenGL 4.1 (open3d 0.19); without it the browser view opens too. Scans up to 1 million triangles show as shaded surfaces there (clicks
     land on the surface), denser ones as points, which look solid at that density. `S` or the
     Shaded/Points button switches; a dense scan is loaded as a surface only when you ask. To always use the browser view, add `"picker": "browser"` to
     `config.json`.
   - **In ZBrush**: **Pick Mode** switches to Move with the action line (press `Y` if the
     Gizmo shows instead). For each landmark select the SubTool (Alt+click), click-drag a
     short action line that *starts* on the landmark, and press **Add Point**. The point is
     filed under Source or Target by which SubTool is active. Solo mode helps when the scans
     overlap.
3. **Allow Scale** (on by default) lets the point pairs and ICP fix a size difference. Turn it
   off if the scans must keep their size.
4. **Points + ICP** does the lot. Or **Align Points** first, then **ICP Refine** (repeatable).
5. **Restore Source** steps back (20 levels). It moves the Source back by the reverse of each
   alignment, so anything you sculpted on it since is kept.

**Auto Align** needs no point pairs: it finds the Source's pose on the Target by itself and
then runs ICP. Its search is rigid (no scaling), so both scans must already be at roughly the
same scale (Auto Align never resizes; use point pairs with Allow Scale when the sizes differ), and they need to share a fair part of their surface (roughly a third or more). Mask
away parts that differ; Ignore Masked applies here too. On symmetric shapes the first pose
can be the wrong way round: **Next Candidate** steps through the other likely poses.

Source is the mesh that moves, Target the one that stays. **Swap Source / Target** exchanges
the roles and keeps the picked points.

Assign hotkeys to **Add Point** the usual way (Ctrl+Alt+click the button).

| Setting | Meaning |
|---|---|
| ICP Iterations | Upper limit; stops early once converged. |
| Overlap % | Share of the Source expected to lie on the Target. Lower it for partial scans. |
| Max Dist % | Matches farther apart than this % of the Target's size are ignored. 0 = off. Starts 3x looser and tightens. |
| Samples K | Thousands of Source points used per iteration. |
| Allow Scale | On by default. Point pairs, Points + ICP and ICP Refine may also resize the Source; Auto Align never does. ICP measures the scale over the whole overlapping surface (tens of thousands of points), so it is far more reliable than the picks alone; use it to bring photogrammetry to a scanner's true scale. Off = rigid. |
| Pt To Plane | Point-to-plane ICP (default). Off = point-to-point, for very noisy data. |
| Ignore Masked | ICP leaves out masked areas on both SubTools, so parts that differ between the scans cannot pull the fit. The whole Source still moves; point pairs are unaffected. The result message reports how many points were ignored. In OBJ mode a SubTool without polypaint exports no mask. |
| Binary Export | Exchange meshes as binary GoZ instead of OBJ text (faster on big scans). The first run exports the Source both ways and compares; if anything differs it switches itself off and uses OBJ. Toggle it off and on to re-check. |
| Reuse Target | Skip re-exporting the Target while its point count, bounding box and export settings are unchanged (only when Ignore Masked is off, since a mask change cannot be seen from the plugin). The server also keeps its search tree. Turn off for one run after sculpting the Target. |

Reported distances are in the model's export units (millimetres if your scans are in mm).

## Merging scans

After alignment, the scans can be fused into one watertight mesh (screened Poisson
reconstruction, like MeshLab):

1. Select each SubTool to merge and press **Add To Merge** (press again to remove it).
2. Set **Merge Depth** (10 resolves about 1/1000 of the model's size; 11 is twice as fine,
   about four times the polygons and three times the time) and press **Merge**.
3. The result is added as a new SubTool right below the Target (or the first listed
   SubTool) and also saved as `import\Merged.obj` in the data folder, in real-world units.

With **Target Fills Gaps** on, the Target (e.g. the photogrammetry) is only used where no
scan covers the surface, so the more accurate scans are not averaged with it. Masked areas
are left out of the merge when **Ignore Masked** is on, which is a quick way to cut away bad
patches. **Trim %** removes the least-supported parts (bridged holes); 0 keeps it watertight.
Merging needs the `open3d` package: run `install.bat` again after updating.

## How it works

ZBrush's Python API can press buttons but cannot read vertices, and has no numpy. So:

- **Picking** reads the action line's start point (`get_transpose()`), which snaps to the surface.
- **Geometry** goes out through `Tool:Export`, as binary GoZ or as OBJ, into a `Z-ICP`
  folder next to the open ZTL (or `work\` when the tool has not been saved yet).
- **Auto Align** uses FPFH shape features and RANSAC on downsampled copies of both meshes,
  refines the best few poses with a short ICP, ranks them by how much of the Source lands
  on the Target, then hands the winner to the normal ICP (`server\global_reg.py`).
- **The server** (`server\icp_server.py`, started by the plugin and left running; the plugin
  hands it jobs as files in `work\ipc`, an HTTP port on localhost:8765 is there for other tools) solves the alignment: Umeyama/Kabsch for the pairs, then trimmed ICP with PCA
  normals and a KD-tree.
- **The result** comes back through `Tool:Import` over the same SubTool. Only the vertex positions in
  the file are rewritten, so topology, vertex order, polypaint and masks are unchanged.

ZBrush keeps an export scale/offset per SubTool, and its internal space has flipped axes. The
server measures that mapping per SubTool from the bounding boxes and confirms the axis flips
from the picked points (they must land on the surface), so the alignment is solved in the space
you see in the viewport, also when the two SubTools carry different export scales.

`work\last_result.json` holds the last 4x4 transform, both in ZBrush space and in export space
(`transform_export`, usable in Blender/CloudCompare on the exported mesh).

## Files

```
plugin\z_icp.py     the ZBrush plugin (stdlib only, runs inside ZBrush)
server\icp_server.py     alignment server (file jobs in work\ipc, HTTP on 127.0.0.1:8765)
server\icp_core.py       alignment maths, GoZ/OBJ reading and vertex rewrite
server\global_reg.py     Auto Align (FPFH + RANSAC global registration)
server\merge.py          Merge (screened Poisson reconstruction, open3d)
server\picker.py         Pick In 3D View window (open3d)
server\web_picker.*      Pick In 3D View in the web browser, when open3d cannot run
server\legacy_bridge.py  helper for Z-ICP Legacy (ZBrush 2021 to 2025)
legacy\                  Z-ICP Legacy: ZScript template (build\ = the plugin to load), start/copy scripts
tests\run_tests.py       maths tests + plugin end to end against a fake ZBrush module
install.bat              one-time setup for all versions; run again after updating
enable_autoload.bat      load the plugin at ZBrush startup
disable_autoload.bat     stop loading it at startup
start_server.bat         start the server by hand (shows its output)
stop_server.bat          stop any running server or Legacy helper
diagnose.bat             writes diagnose.txt (Python, numpy/scipy/open3d load check) for bug reports
run_tests.bat            run the test suite
```

Created at run time (not part of the download): `config.json`, `server\.venv\`, `work\`
(logs, state, small exchange files) and a `Z-ICP` data folder next to each ZTL you align
in. That folder stays small:

- During a run it holds the exports of the Source and Target. The Source export and the
  aligned mesh are deleted as soon as ZBrush has imported the result.
- The Target export stays (one file, in the format in use) so **Reuse Target** can skip
  exporting it again. With Reuse Target off it is deleted too.
- No backup copies: **Restore Source** only needs the move it undoes. A copy is kept only
  when ZBrush's import of the result looks wrong (2026+ plugin), so Restore can bring back
  the exact mesh. To keep copies anyway, add `"backups": 3` (copies for the last 3
  alignments) to `config.json`. `"max_undo"` sets the number of Restore steps (default 20).
- `import\Merged.obj` is the last Merge result, in real-world units.
- **Clean Up** (in the Help section) deletes everything above except `Merged.obj`, after
  asking. Restore Source keeps working. Deleting the whole folder by hand is safe too.

## Troubleshooting

- **Self Test** writes `work\selftest.txt` with everything the plugin reads from ZBrush.
  Attach it, with `work\plugin.log` and `work\server.log`, when you report a problem.
- **The palette does not appear**: run `enable_autoload.bat` again and restart ZBrush fully.
  Check that the folder path has no unusual characters, or load the plugin by hand.
- **"Server did not come up"**: run `start_server.bat` and read its output. Usually the
  Python environment is missing or broken: run `install.bat` again.
- **`install.bat` cannot set up Z-ICP's own Python**: it downloads
  `https://api.nuget.org/v3-flatcontainer/python/3.12.10/python.3.12.10.nupkg` once. Without
  internet access (or if a firewall blocks it), download that file on another PC, put it next
  to `install.bat` and run `install.bat` again.
- **Moved the Z-ICP folder?** Run `install.bat` again: it rebuilds the environment for the
  new place.
- **"Picked points do not lie on the mesh"**: the action line did not start on the surface,
  or the SubTool was not the active one when the point was added.
- **Mesh jumps or rescales after import**: **Restore Source**, then run **Self Test**.
- SubTools with subdivision levels are aligned at the current level; use the highest.
- **Where did the result go?** A successful pick or alignment is a one-line summary in
  ZBrush's note bar at the top (pairs, RMS, time); only errors and warnings open a dialog.
  For testing, add `"verbose": true` to `config.json` (next to `install.bat`): every result
  then opens a dialog with the full report and timings. It is read each time, no restart needed.
- Port 8765 is taken by another program: change `port` in `config.json` (and in `start_server.bat` if you use it). `install.bat` resets it to 8765.

## Running the tests

`run_tests.bat` (or `server\.venv\Scripts\python.exe tests\run_tests.py`) runs the maths
tests and drives the whole plugin against a fake `zbrush` module, no ZBrush needed.

## Thanks

Z-ICP stands on the work of these open-source projects:

- [NumPy](https://github.com/numpy/numpy): all the array maths.
- [SciPy](https://github.com/scipy/scipy): the KD-trees behind every nearest-neighbour search
  in ICP, Auto Align and the point checks.
- [Open3D](https://github.com/isl-org/Open3D): screened Poisson reconstruction for Merge, and
  the Pick In 3D View window.
- [Python](https://github.com/python/cpython), and the Python scripting Maxon added to ZBrush.

And on these papers:

- P. J. Besl and N. D. McKay, "A Method for Registration of 3-D Shapes" (1992): ICP.
- Y. Chen and G. Medioni, "Object Modelling by Registration of Multiple Range Images" (1992):
  point-to-plane ICP.
- S. Umeyama, "Least-Squares Estimation of Transformation Parameters Between Two Point
  Patterns" (1991): the point-pair fit, with scale.
- R. B. Rusu, N. Blodow and M. Beetz, "Fast Point Feature Histograms (FPFH) for 3D
  Registration" (2009): Auto Align.
- M. Kazhdan and H. Hoppe, "Screened Poisson Surface Reconstruction" (2013): Merge.

## License

[MIT](LICENSE)

ZBrush is a trademark of Maxon Computer GmbH. Z-ICP is an independent project and is not
affiliated with, sponsored or endorsed by Maxon.
