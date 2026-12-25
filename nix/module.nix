# NixOS module: installs iPod Companion and opens it when an iPod is connected.
#
#   iPod's disk appears ──► udev ──► your systemd ──► ipod-companion.service (the window)
#
# Nothing waits in the background: udev starts the app, and closing the window ends it.
{ config, lib, pkgs, ... }:

let
  cfg = config.programs.ipod-companion;
in
{
  options.programs.ipod-companion = {
    enable = lib.mkEnableOption "iPod Companion, a GNOME app that shows what is on a connected iPod";

    package = lib.mkOption {
      type = lib.types.package;
      default = pkgs.callPackage ../package.nix { };
      defaultText = lib.literalExpression "pkgs.callPackage ./package.nix { }";
      description = "The iPod Companion package to install.";
    };

    openOnConnect = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = ''
        Open the app when an iPod is connected, and after login when one
        already is.
      '';
    };
  };

  config = lib.mkIf cfg.enable {
    environment.systemPackages = [ cfg.package ];

    # The partition with the music on it, on any iPod (Apple's USB product IDs
    # 12xx). iPhones have such IDs too, but never show up as a disk.
    services.udev.extraRules = lib.mkIf cfg.openOnConnect ''
      ACTION!="remove", SUBSYSTEM=="block", ENV{DEVTYPE}=="partition", ENV{ID_FS_USAGE}=="filesystem", ATTRS{idVendor}=="05ac", ATTRS{idProduct}=="12*", SYMLINK+="ipod", TAG+="systemd", ENV{SYSTEMD_USER_WANTS}+="ipod-companion.service"
    '';

    systemd.user.services.ipod-companion = lib.mkIf cfg.openOnConnect {
      description = "iPod Companion, for the iPod that was connected";
      wantedBy = [ "graphical-session.target" ]; # connected before logging in
      partOf = [ "graphical-session.target" ];
      after = [ "graphical-session.target" ];
      unitConfig = {
        ConditionPathExists = "/dev/ipod";
        ConditionEnvironment = [
          "|WAYLAND_DISPLAY"
          "|DISPLAY"
          "!XDG_SESSION_CLASS=greeter" # not on the login screen
        ];
      };
      enableDefaultPath = false; # the session's own PATH, for the apps it opens
      serviceConfig = {
        ExecStart = "${lib.getExe cfg.package} --connected";
        Slice = "app.slice";
      };
    };
  };
}
