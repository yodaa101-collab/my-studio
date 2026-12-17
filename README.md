# My Studio

**Private AI photo editing on your own Windows laptop.** Describe the change you want in plain words, and My Studio edits the photo for you – on your PC, with no uploads, no account and no subscription.

> Your photos and prompts never leave your computer. My Studio has no telemetry and works offline once it is set up.

---

## What you can do

| | |
|---|---|
| **Edit a photo with words** | "Make the lighting brighter", "change his shirt to navy blue", "replace the background with a beach". |
| **Create an image from text** | Describe a picture and generate it (FLUX.2 Klein). |
| **Upscale** | Make a small image four times larger and sharper (Real-ESRGAN). |
| **Advanced Edit** | Use a second picture as a reference, or copy a pose from one photo to another (Qwen Image Edit). |
| **Prompt library** | 18 ready-made presets such as *Retain Same Couple* or *Bright Neutral Daylight*, 7 one-click combinations, and your own presets with hotkeys. |
| **Before and after** | See the result next to the original the moment it is made. |
| **Quality modes** | Fast, Balanced, High Quality, Maximum Quality, Manual – or let **Intelligent Auto** choose for the task and the free memory. |

My Studio also protects your PC: only one heavy AI job runs at a time, and a memory guard stops a job before Windows runs out of memory.

## Will it run on my PC?

My Studio needs:

- **Windows 11, 64-bit**
- **Intel Arc graphics** – an Intel Arc graphics card, or a laptop with an Intel Core Ultra processor and Arc graphics
- **32 GB RAM** (16 GB is untested and limited to Fast mode)
- **About 100 GB free disk space** (the AI models are about 75 GB)

**Not sure? Run the free checker first.** It only reads your hardware details. It changes nothing, installs nothing and sends nothing anywhere.

1. Download [`tools/Check-MyPC.ps1`](tools/Check-MyPC.ps1) (click the file, then the download button).
2. Right-click the downloaded file → **Run with PowerShell**.
   If Windows asks about the execution policy, answer **Y** for this one run.

You get a clear answer for each item:

```text
  [ OK ] Windows        Microsoft Windows 11 Home, 64-bit (build 26300).
  [ OK ] Memory         32 GB RAM. Enough for every tool, including Advanced Edit.
  [ OK ] Graphics       Intel(R) Arc(TM) Graphics (driver 32.0.101.9175).
  [ OK ] Disk space     533 GB free on C:. The models need about 75 GB.
  [INFO] AI Playground  Intel AI Playground is not installed yet. That is step 1 of the install guide.

  RESULT: Your PC is ready for My Studio.
```

## Install in 3 steps

1. **Install Intel AI Playground** (free, from Intel): [AI Playground releases](https://github.com/intel/AI-Playground/releases). Open it, finish its ComfyUI setup, and download the Mage edit workflow's models there. This one-time step needs internet.
2. **Download My Studio** from the [Releases page](https://github.com/yodaa101-collab/my-studio/releases) (`MyStudio-<version>-win64.zip`) and extract the **whole** ZIP to a folder you can write to.
3. **Double-click `MyStudio.exe`.** It checks your setup and tells you in plain words if anything is missing. Python and everything else it needs are included.

Your output folder defaults to `Pictures\MyStudio` (change it under **Image tools → Choose output folder**). Your library, settings and history are kept in `%LOCALAPPDATA%\MyStudio`, so they survive updates.

**"Windows protected your PC" / unknown publisher?** This free build is not code-signed yet. Check the ZIP against the SHA-256 shown on the release page, and only continue if you trust where you downloaded it.

## Tips for good results

- **Say what to change, and what to keep.** "Change only the man's shirt to navy blue; keep everything else the same" works better than a long story.
- **Use the presets** to protect faces, clothes and background while you change one thing.
- **Start with Intelligent Auto.** Higher modes take longer and do not always look better – My Studio's own tests showed where they help.
- **Check every result.** AI edits can change faces, hands, proportions or background details. Two-person and pose-transfer edits are still experimental.

## Prompt library

The library starts empty so you stay in control. Type an instruction directly, add your own presets, or click **Import** and choose the optional [starter pack](starter-pack.json) from the app folder. You can edit, reorder, favourite, combine, import and export presets, and give them hotkeys. **Clear selection** removes the presets from the current prompt.

## Quality modes

| Mode | What to expect |
| --- | --- |
| Intelligent Auto | Picks settings for the tool, the task and the available memory. |
| Fast | Smaller working size and fewer steps – quickest. |
| Balanced | More sampling steps at the Fast size. |
| High Quality | Larger working size on models where that was shown to help. |
| Maximum Quality | Most demanding settings. Extra time and memory may give little visible gain. |
| Manual | Set steps, size, sampler and other supported settings yourself, within safe limits. |

## Questions

**Does it need the internet?** Only for the one-time setup (installing AI Playground and downloading the models). After that it works fully offline.

**Is it free?** Yes. The code is open source under the GNU GPL v3 licence (see below for the models).

**Does it work with NVIDIA or AMD graphics?** Not yet. My Studio uses Intel AI Playground, which needs Intel Arc graphics.

**Where are my edited photos?** In your output folder, `Pictures\MyStudio` unless you changed it.

**Something went wrong.** The app explains most problems on screen. If a job stops because memory is low, close other apps (especially browsers) and try again, or choose Fast mode.

## Use it responsibly

Only edit photos of yourself, fictional people, or adults who have agreed to it. Never use My Studio to create intimate, deceptive or harmful images of real people – this is illegal in many countries.

## For developers

Build the Windows package with `build_release.ps1` (64-bit Python, Pillow and PyInstaller 6.22.3 required). The PC checker's self-test is `tools/Check-MyPC.selftest.ps1`.

## Licence

My Studio's own code is free software under the [GNU General Public License v3.0](LICENSE) (GPL-3.0-or-later), because it runs together with ComfyUI, which uses the same licence. You may use, share and sell it, as long as you pass on the same rights and the source code. The Windows package also contains Python, Tcl/Tk, Pillow and the PyInstaller bootloader under their own terms. AI models are **not** included – you download them through AI Playground under their own licences. Details: [third-party notices](THIRD-PARTY.md).
