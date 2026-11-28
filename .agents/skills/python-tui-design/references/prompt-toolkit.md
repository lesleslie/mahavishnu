# prompt_toolkit

**Two jobs.** prompt_toolkit owns the *interactive* layer - keyboard, cursor,
completion, history, key bindings, full-screen layouts - and it is the input half of
the classic Python CLI stack, with Rich rendering the output half. It powers IPython,
ptpython, mycli/pgcli/litecli, pyvim, pymux, and Pydantic's `pax` coding-agent TUI.

*API claims below were verified by running them against prompt_toolkit 3.0.53 on
Python 3.14.*

## Prompt style

Single-line input with completion, history and syntax highlighting:

```python
from prompt_toolkit import prompt
from prompt_toolkit.completion import WordCompleter

cmd_completer = WordCompleter(["help", "list", "quit"])
text = prompt("> ", completer=cmd_completer)
```

Use `PromptSession` rather than `prompt()` when the program asks more than once: it
keeps history, completion state and key bindings across calls.

```python
from prompt_toolkit import PromptSession
from prompt_toolkit.completion import WordCompleter
from prompt_toolkit.history import FileHistory

session = PromptSession(
    history=FileHistory("~/.mytool_history"),
    completer=WordCompleter(["help", "list", "quit"]),
)
text = session.prompt("> ")
```

## Full-screen application

`Application` is the full-screen surface: a `Layout` of containers (`HSplit`,
`VSplit`, `FloatContainer`) holding `Window`s, each driven by a control
(`FormattedTextControl` for output, `BufferControl` for input), with `KeyBindings` for
the keyboard.

```python
import asyncio

from prompt_toolkit.application import Application
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import HSplit, Layout, Window
from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl

kb = KeyBindings()


@kb.add("c-c")
def _cancel(event):
    event.app.exit(exception=KeyboardInterrupt)


class Shell(Application):
    def __init__(self):
        super().__init__(layout=self._layout(), key_bindings=kb, full_screen=False)
        self.lines = []

    def _layout(self):
        body = Window(FormattedTextControl(self._body), wrap_lines=True)
        editor = Window(BufferControl())
        return Layout(HSplit([body, editor]), focused_element=editor)

    def _body(self):
        return "\n".join(self.lines)

    def say(self, text):
        self.lines.append(text)
        self.invalidate()


asyncio.run(Shell().run())
```

What matters here:

- **`Application` is asyncio-native.** `asyncio.run(app.run())`, and background work is
  a plain `asyncio.create_task(...)` on the app's own event loop. There is no separate
  UI thread to marshal results onto, which is why streaming and agent workloads fit
  it.
- **Mutate state, then `self.invalidate()`.** Nothing else triggers a repaint; do not
  redraw on a timer.
- **`full_screen=False`** renders inline under the shell prompt; **`full_screen=True`**
  takes the alternate screen.
- **`Ctrl+C` is not quit by default.** Bind `c-c` and decide whether it cancels the
  current work or exits the program.

## Streaming agent transcript

The shape most terminal agents need: a scrolling transcript, a status row, and an
input line that stays live while the model streams. That is a three-region `Layout`,
and it is why an agent TUI pairs prompt_toolkit with Rich, since the transcript
renders as markup while the input stays a prompt_toolkit buffer.

```python
import asyncio

from prompt_toolkit.application import Application
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import HSplit, Layout, Window
from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
from prompt_toolkit.patch_stdout import patch_stdout

kb = KeyBindings()


@kb.add("c-c")
def _cancel(event):
    event.app.exit(exception=KeyboardInterrupt)


class AgentApp(Application):
    def __init__(self):
        super().__init__(layout=self._layout(), key_bindings=kb, full_screen=False)
        self.transcript = []
        self.status = "idle"

    def _layout(self):
        return Layout(
            HSplit(
                [
                    Window(FormattedTextControl(self._transcript_text), wrap_lines=True),
                    Window(FormattedTextControl(lambda: self.status), height=1),
                    Window(BufferControl()),
                ]
            )
        )

    def _transcript_text(self):
        return "\n".join(self.transcript)

    def append(self, line):
        self.transcript.append(line)
        self.invalidate()

    async def stream(self, chunks):
        async for chunk in chunks:
            self.append(chunk)
        self.status = "idle"
        self.invalidate()
```

`FormattedTextControl` accepts plain text. Use `HTML(...)` only for markup the program
controls - model output containing `<` or `&` breaks HTML parsing. `patch_stdout`
redirects `print()` from library code into the app's screen instead of letting it
corrupt the display.

## Rich with prompt_toolkit

Rich renders; prompt_toolkit interacts. They do not merge on their own: a Rich
`Console` writing to stdout while the app owns the screen corrupts the display, and a
Rich renderable does not drop into a prompt_toolkit control. Convert instead.

```python
import io

from prompt_toolkit.formatted_text import ANSI
from rich.console import Console

buffer = io.StringIO()
console = Console(file=buffer, force_terminal=True)
console.print("[bold green]done[/]")

control_text = ANSI(buffer.getvalue())
```

Keep the `Console` off stdout while the app is running, and use
`Console(stderr=True)` for diagnostics so stdout carries only the program's result.

## Testing prompt_toolkit

Drive the app through a pipe instead of a real terminal: `create_pipe_input` feeds
keystrokes and `DummyOutput` swallows the screen.

```python
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from prompt_toolkit.shortcuts import PromptSession

with create_pipe_input() as pipe:
    pipe.send_text("hello\n")
    session = PromptSession(input=pipe, output=DummyOutput())
    assert session.prompt("> ") == "hello"
```

For a full-screen `Application`, the input and output go on the **constructor** -
`Application(input=pipe, output=DummyOutput())` - and the app is driven by awaiting
`run_async()`, which takes no input or output of its own:

```python
await app.run_async()
```

Assert on state, not on painted frames: prompt_toolkit has no snapshot-testing layer
like `pytest-textual-snapshot`.

## Pitfalls

1. **`Ctrl+C` raises `KeyboardInterrupt`; it does not quit.** Bind `c-c` to decide
   whether it cancels or exits, or the user kills the process instead of the turn.
2. **Prompts draw on stdout by default**, even when stdout is piped - pass
   `output=create_output(stdout=sys.stderr)` (from `prompt_toolkit.output`) when stdout
   carries the result.
3. **`get_app()` raises outside an application context.** Call it only from inside a
   running app or a control.
4. **Never write to stdout from a task while the app owns the screen** - use
   `patch_stdout`, a Rich `Console` on a buffer, or `app.run_in_terminal(...)` to hand
   the terminal over.
5. **Key encoding is not uniform.** `Shift+Enter` and `Ctrl+Enter` do not arrive from
   every terminal, the Kitty keyboard protocol changes what is delivered, and `Enter`
   versus `Ctrl+J` differ per multiplexer. Test the keys you actually bind.
6. **For one-off prompts inside CLI tools, use `questionary`** (built on
   prompt_toolkit) - much simpler API than hand-rolling `Dialog` or `radiolist_dialog`:

```python
import sys
import questionary

answer = questionary.text("What's your name?").ask()
if answer is None:  # .ask() turns Ctrl-C into None
    sys.exit(130)
choice = questionary.select(
    "Pick a color",
    choices=["red", "green", "blue"],
).unsafe_ask()  # raises KeyboardInterrupt instead
```

`.ask()` catches Ctrl-C, prints "Cancelled by user" to stdout, and returns `None`;
check for `None` and exit 130. `kbi_msg=""` still prints a blank line, so when stdout
carries the result, call `.unsafe_ask()` and catch `KeyboardInterrupt`. For a single
select without questionary, prompt_toolkit 3.0.52+ has a built-in `choice()`.
