{
  description = "iPod Companion: a GNOME app that opens when an iPod is connected and shows what is on it";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.11";

  outputs = { self, nixpkgs }:
    let
      systems = [ "x86_64-linux" "aarch64-linux" ];
      forAll = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});
    in
    {
      packages = forAll (pkgs: rec {
        ipod-companion = pkgs.callPackage ./package.nix { };
        default = ipod-companion;
      });

      overlays.default = final: _prev: {
        ipod-companion = final.callPackage ./package.nix { };
      };

      # programs.ipod-companion.enable = true;  → the app, opened when an iPod is connected
      nixosModules.default = import ./nix/module.nix;

      # syntax errors, undefined names, unused imports
      checks = forAll (pkgs: {
        pyflakes = pkgs.runCommand "ipod-companion-pyflakes" { nativeBuildInputs = [ pkgs.python3Packages.pyflakes ]; } ''
          pyflakes ${./ipod_companion} ${./tests}
          touch $out
        '';
      });

      devShells = forAll (pkgs: {
        default = pkgs.mkShell {
          inputsFrom = [ self.packages.${pkgs.stdenv.hostPlatform.system}.default ];
        };
      });
    };
}
