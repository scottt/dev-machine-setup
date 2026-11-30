Modify the @desktop-background-install Python script to:

* Copy `data/bg.png` to `$HOME/.local/share/backgrounds/`
* Set `org.gnome.desktop.background picture-uri` to the absolute file URI of the installed image in the current user's home directory.
* Set gsettings `org.gnome.desktop.background picture-options` to 'zoom'
