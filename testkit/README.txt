SATURN ONLINE TEST KIT  (temporary: everything goes back the way it was)
==========================================================================

For one measurement session only. You need: a Saturn with a NetLink modem and a Satiator, a
DreamPi that already plays NetLink games, and a PC or Mac. The test games come ready in the kit.

A. THE SD CARD  (on your PC or Mac)
 1. Unzip sbtest-card.zip.
 2. Put the Satiator's SD card in the computer. Open Terminal (Mac) or PowerShell (Windows) in
    the unzipped folder and type:
        Mac:      python3 cardkit.py install /Volumes/NAME      (NAME = your card)
        Windows:  python cardkit.py install E:                  (E: = your card's drive letter)
    If the computer offers to install Python or "developer tools", accept, then type it again.
    It shows the card's name and asks you to type it. Nothing of yours is deleted: anything it
    replaces is kept beside it. The last line says "Done".

B. THE DREAMPI  (from the same Terminal or PowerShell)
 1. ssh pi@dreampi.local          (or pi@ the DreamPi's address; your DreamPi password)
 2. Then this one line (4 = it stops by itself after 4 hours; at most 12):
        curl -fsSLO https://raw.githubusercontent.com/R11/switchboard/<PIN>/helper/lab/sbtest.sh && sudo sh sbtest.sh start 4
    The last line says "sbtest: running until HH:MM".

C. PLAY
 Put the card in the Satiator and turn the Saturn on. Aether goes online by itself (it calls
 7926 through your DreamPi; you never dial). Meet us in room 98 at the agreed time.

D. AFTERWARDS  (in this order)
 1. Turn the Saturn off.
 2. On the DreamPi:  sudo sh sbtest.sh stop     (it also stops by itself when the time runs
    out, or if the DreamPi restarts)
 3. Send us the results file it names. From your computer:
        scp "pi@dreampi.local:sbtest-results/*" .
 4. Card back as it was:  python3 cardkit.py restore /Volumes/NAME   (Windows: python ... E:)
    The test games and the kit's files go into the card's sbtest folder; delete it when you like.
    If it stops part-way, just run it again.
 5. Optional, on the DreamPi:  sudo sh sbtest.sh forget

NOT CHANGED BY THE KIT: your DreamPi's files and services (dreampi.py, netlink.py, dreampi.service);
netlink_config.ini is never written by the kit (DreamPi itself may refresh it from upstream when it
starts, as on any reboot); every other dial code (Dreamcast, classic NetLink and XBAND, homebrew
numbers); your Satiator's menu.bin; and your saves (any save made during the test stays on the card).
THE TEST CARD runs with Aether's per-game saves off, so your Saturn's own save memory is left alone;
restore puts your own Aether settings back.
WHILE THE TEST CARD IS IN: anyone on your home network can open http://dreampi.local:7926/ and
press buttons on your Saturn. Restoring the card ends that.
THE TEST GAMES are for this test only: restore takes them off the card.
PROBLEMS: "sudo sh sbtest.sh status" shows what is running. Restarting the DreamPi always puts
it back to normal. "python3 cardkit.py verify ..." checks the kit on the card.
