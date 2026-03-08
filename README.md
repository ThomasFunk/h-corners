# h-corners

A lightweight standalone hot-corners tool for Labwc (Wayland),
inspired by modern desktop workflows.

Currently it's a work in progress and will change frequently.

## Features
- **Dwell Time:** Configurable wait time before a corner action triggers.
- **Visual Feedback:** A subtle “Wi-Fi-wave” style animation while hovering
  in a hot corner.
- **Native Wayland Integration:** Uses `zwlr-layer-shell-v1` for precise
  trigger zone placement.
- **Lightweight:** Minimal Python application with a small runtime footprint.

## Installation

### 1) System dependencies
You need at least:
- Python 3.11+
- `venv` + `pip`
- Cairo


Examples (optional):

```bash
# Debian/Ubuntu
sudo apt install python3 python3-venv python3-pip libcairo2

# Arch
sudo pacman -S python python-pip cairo

# Fedora
sudo dnf install python3 python3-pip cairo
```

### 2) Virtual environment and Python packages

```bash
cd ~/workset/h-corners
python3 -m venv venv
source venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

### 3) Wayland protocols (only if you want to regenerate them)
Generated files are already included in `protocols/`.
Regenerate only when needed:

```bash
mkdir -p protocols

# Core / stable
python3 -m pywayland.scanner -o protocols wayland_xml/wayland.xml
python3 -m pywayland.scanner -o protocols /usr/share/wayland-protocols/stable/xdg-shell/xdg-shell.xml

# wlroots layer-shell
python3 -m pywayland.scanner -o protocols wayland_xml/wlr/unstable/wlr-layer-shell-unstable-v1.xml
```

### 4) Run

```bash
./venv/bin/python hcorners.py
```

Optional with detailed logs:

```bash
./venv/bin/python hcorners.py --verbose
```

Important config options in `hcorners.conf`:
- `hit_size` (Global): minimum effective corner size (more reliable detection with small `size` values)
- `verbose` (Global): detailed runtime logs without CLI flag

## Development

Local development workflow:

```bash
cd ~/workset/h-corners
source venv/bin/activate
pip install -r requirements.txt
python hcorners.py -c hcorners.conf -l startlog.txt --verbose
```

Useful checks:

```bash
python -m py_compile hcorners.py
python -c "import cairo, pywayland; print('deps ok')"
```

## Troubleshooting

- `ModuleNotFoundError: No module named 'cairo'`
  - Cause: Python dependency is missing in the active venv.
  - Fix: Activate the venv and run `pip install -r requirements.txt` again.

- Missing Wayland globals (e.g. `wl_compositor`, `wl_shm`, `zwlr_layer_shell_v1`)
  - Cause: The session is not compatible or does not provide a suitable wlroots/layer-shell stack.
  - Fix: Start in a Wayland session with layer-shell support (e.g. Labwc/Sway).

## Quick Check

```bash
./venv/bin/python -V
./venv/bin/python -c "import cairo, pywayland; print('ok')"
```