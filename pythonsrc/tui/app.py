from rich.text import Text
from textual.app import App, ComposeResult
from textual.widgets import Footer, Header, Input, Label
from textual.containers import Container


class FlowTUI(App):
  BINDINGS = [("d", "toggle_dark", "Toggle dark mode")]
  CSS_PATH = "css/flow.tcss"

  TITLE = "Flow State"

  def compose(self) -> ComposeResult:
    yield Header(show_clock=True, icon=Text("~", style="bold"))

    yield Container(
      Label("Project", classes="legend"),
      Input(value="hello", disabled=True),
      classes="input-box",
    )
    yield Footer()

  def on_mount(self) -> None:
    pass
  
  def action_toggle_dark(self) -> None:
    self.theme = (
      "textual-dark" if self.theme == "textual-light" else "textual-light"
    )

  
if __name__ == "__main__":
  app = FlowTUI()
  app.run()
