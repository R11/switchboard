# Windows

On Windows, use WSL2 (Ubuntu) with Docker Desktop, and run every command from this guide inside the Ubuntu
terminal. The build scripts are bash and the compiler runs in Docker, so this is the supported route. The patcher
alone also runs in native Windows Python (see the end of this page).

## Install (once)

1. Open PowerShell as Administrator and run:

   ```powershell
   wsl --install -d Ubuntu-22.04
   ```

   Restart Windows when asked. Then open "Ubuntu 22.04" from the Start menu and create a Linux user name and
   password.
2. Install Docker Desktop for Windows (https://www.docker.com/products/docker-desktop/). In Settings:
   - General: turn on "Use the WSL 2 based engine".
   - Resources > WSL integration: turn on Ubuntu-22.04.

   Apply and restart Docker Desktop.
3. In the Ubuntu terminal:

   ```sh
   sudo apt update && sudo apt install -y git python3 openssh-client build-essential
   docker run --rm hello-world          # must print "Hello from Docker!"
   ```

4. Get the code into your Linux home folder. Do not use `/mnt/c/...`: it is slow, and it breaks file permissions
   and line endings.

   ```sh
   mkdir -p ~/saturn && cd ~/saturn
   git clone git@github.com:R11/switchboard.git      # private: needs your GitHub SSH key (or use gh auth login)
   git clone https://github.com/R11/saturn-libs.git
   cd switchboard
   ```

Then follow [building.md](building.md) from step 1, typing the commands in this terminal.

## Files on the Windows side

- Windows drives are under `/mnt/c`, `/mnt/d` and so on. Your images can stay on Windows, for example
  `python3 mkonline.py all "/mnt/c/Users/you/Saturn images" ~/online-out`.
- To open a Linux folder in Explorer, run `explorer.exe .` in it. Linux files also appear in Explorer under
  `\\wsl$\Ubuntu-22.04\home\<you>`.
- An SD card reader that WSL does not show under `/mnt/<letter>` can be mounted:
  `sudo mkdir -p /mnt/e && sudo mount -t drvfs E: /mnt/e`.
- Hard links cannot cross drives. If the output is on a different drive from the images, the patcher copies the
  audio tracks, which takes more space.

## The patcher in native Windows Python

`mkonline.py`, `mkdisc.py` and the `patches/*/mk*.py` scripts use only the Python standard library. They have no
shell commands and no fixed paths, and they write the cue with LF line endings, so the output matches the
reference on every system. With Python 3 from python.org, in PowerShell in the repository folder:

```powershell
py mkonline.py list
py mkonline.py all "C:\Saturn images" "C:\online-out"
```

The switchboard and hooks still have to be built (in WSL), or taken from a prebuilt kit's `bin/` folder. This
route has not been run on Windows yet. If it fails, use WSL.

## The DreamPi installer

Run `helper/install-dreampi.sh pi@<address>` from the Ubuntu terminal; WSL has `ssh` and `scp`. Without WSL, see
[dreampi.md](dreampi.md), "From Windows".
