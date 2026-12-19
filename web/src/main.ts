import "./fonts.css"; // IBM Plex, bundled: the app needs no network
import "./styles.css";
import "./ui/legacyStorage"; // before anything reads a saved preference
import "./ui/themeMode"; // applies data-theme before first paint
import "./ui/customTheme"; // applies stored chrome colours

// ?view=run is the phone page for the open board run: no editor, no workspaces
if (new URLSearchParams(location.search).get("view") === "run") {
  void import("./app/runPhone").then((m) => m.startRunPhone());
} else {
  void import("./app/shell").then((m) => void new m.App().start());
}
