{
  lib,
  python3Packages,
  wrapGAppsHook4,
  gobject-introspection,
  gtk4,
  ffmpeg-headless,
  gst_all_1,
  libadwaita,
}:

let
  appId = "io.github.kalenig.IpodCompanion";
in
python3Packages.buildPythonApplication {
  pname = "ipod-companion";
  version = "0.5.0";
  pyproject = true;

  # only what the app is made of, so editing the README doesn't rebuild it
  src = lib.fileset.toSource {
    root = ./.;
    fileset = lib.fileset.unions [ ./pyproject.toml ./ipod_companion ./data ./tests ];
  };

  build-system = [ python3Packages.setuptools ];
  dependencies = with python3Packages; [ pygobject3 mutagen pillow cryptography ];

  nativeBuildInputs = [ wrapGAppsHook4 gobject-introspection ];
  buildInputs = [ gtk4 libadwaita ] ++ (with gst_all_1; [ gstreamer gst-plugins-base gst-plugins-good gst-libav ]);

  # the parts that read and change the iPod, on made-up ones
  nativeCheckInputs = [ python3Packages.unittestCheckHook ffmpeg-headless ];
  unittestFlags = [ "-s" "tests" ];

  # one wrapper: python's, with the GApps environment
  dontWrapGApps = true;
  preFixup = ''
    makeWrapperArgs+=("''${gappsWrapperArgs[@]}" --prefix PATH : ${lib.makeBinPath [ ffmpeg-headless ]})
  '';

  postInstall = ''
    install -Dm644 data/${appId}.desktop -t $out/share/applications
    install -Dm644 data/${appId}.service -t $out/share/dbus-1/services
    substituteInPlace $out/share/dbus-1/services/${appId}.service --replace-fail @out@ $out
    install -Dm644 data/icons/${appId}.svg -t $out/share/icons/hicolor/scalable/apps
    install -Dm644 data/icons/${appId}-symbolic.svg -t $out/share/icons/hicolor/symbolic/apps
  '';

  meta = {
    description = "GNOME app that opens when an iPod is connected and shows what is on it";
    mainProgram = "ipod-companion";
    license = lib.licenses.mit;
    platforms = lib.platforms.linux;
  };
}
