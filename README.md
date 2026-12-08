# My Studio

My Studio is a local Windows image editor for Intel Arc. Use it to edit an image from a written instruction, generate an image from text, or upscale an existing image. Prompts and images stay on your PC. My Studio has no telemetry.

## Requirements

- 64-bit Windows 11 with an Intel Arc GPU and a compatible Intel graphics driver.
- About 32 GB of system RAM. Close memory-intensive apps before starting an image job.
- Intel AI Playground with its ComfyUI backend set up and the Mage edit model and its dependencies downloaded. The reference setup uses AI Playground 3.3.0 and ComfyUI 0.34.0.
- For optional tools, use AI Playground to set up the model files listed by My Studio. Generation uses FLUX.2 Klein 4B FP8, upscaling uses Real-ESRGAN, and Advanced Edit uses Qwen Image Edit and optional pose tools.

Install Intel AI Playground from its official Windows releases. [Intel AI Playground releases](https://github.com/intel/AI-Playground/releases)

## Install and run

1. Open AI Playground, finish its ComfyUI setup, and download the Mage edit workflow’s model files there. This initial setup requires internet access.
2. Extract the entire `MyStudio-<version>-win64.zip` to a folder you can write to. Keep `MyStudio.exe` with its bundled folders.
3. Double-click `MyStudio.exe`. My Studio checks the local installation and explains any missing requirements. Python and Pillow are included in the package.
4. Select **Image tools → Choose output folder** in My Studio. The default is `Pictures\MyStudio`. The prompt library, settings and history are stored under `%LOCALAPPDATA%\MyStudio`. Keep that folder when replacing the app with a newer version.

Windows SmartScreen may show an “unknown publisher” warning because this build is unsigned. Verify the ZIP against the SHA-256 published with the release and only continue if you trust its source.

## Prompt library

The library starts empty. Type an instruction directly, add and organize your own presets, or use **Import** to load the optional [starter pack](starter-pack.json). Import it from the extracted app folder. The library supports editing, reordering, favourites, hotkeys, combinations, and import and export. Use **Clear selection** to clear the presets applied to the current prompt.

## Quality modes

| Mode | What to expect |
| --- | --- |
| Intelligent Auto | Picks settings for the tool, task, and available memory. |
| Fast | Uses smaller working dimensions and fewer steps. |
| Balanced | Increases sampling steps at Fast dimensions. |
| High Quality | Uses larger working dimensions on supported models. |
| Maximum Quality | Tries more demanding settings. Extra time and memory may produce little visible gain. |
| Manual | Lets you adjust supported sampler and image settings. |

Larger modes can take longer and may trigger the memory guard. Only one heavy image job runs at a time. Generated edits can change identity, proportions, hands or background details. Two-person and pose transfer edits are experimental. Check the result before sharing it.

Use My Studio responsibly. Only edit images of yourself, fictional people or adults who have consented.

## Build from source

Run `build_release.ps1` on Windows with 64-bit Python, Pillow and PyInstaller 6.22.3 already installed. See [third-party notices](THIRD-PARTY.md) for runtime components and model licensing.
