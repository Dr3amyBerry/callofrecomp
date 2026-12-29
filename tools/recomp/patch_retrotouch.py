"""Small, exact patches of the pinned RetroTouch 1.0.0-beta.4.

Look-while-holding buttons (FIRE) draw like the move stick while pressed:
the ring stays in place and the button face follows the finger (clamped to
the ring), so aiming with FIRE is visible. Input handling is unchanged: the
finger keeps the button it started on, and dragging over other buttons does
not trigger them.

Buttons and the move stick are round, but upstream stores their size as a
fraction of each axis, so on a wide phone their selection box, touch area and
distance to the border were twice as wide as the circle on screen. They now
follow the circle, and a layout takes up to 32 buttons instead of 16.

The build compiles only these classes and replaces them in the AAR's
classes.jar; anything other than the exact upstream source fails.
"""
from pathlib import Path
import zipfile

SOURCE_ZIP = 'RetroTouch/source/RetroTouch-1.0.0-beta.4-source.zip'
MEMBER = 'RetroTouch-1.0.0-beta.4/retrotouch/src/main/java/com/ast/retrotouch/'
CLASSES = ('RetroTouchView', 'RetroTouchControl', 'RetroTouchLayout')

OLD = """        paint.setStyle(Paint.Style.FILL);
        paint.setColor(withAlpha(pressed ? Color.rgb(190, 190, 190) : Color.rgb(105, 105, 105), alpha));
        canvas.drawCircle(cx, cy, radius, paint);
        stroke.setColor(withAlpha(Color.rgb(220, 220, 220), alpha));
        canvas.drawCircle(cx, cy, radius, stroke);
        paint.setColor(withAlpha(Color.WHITE, alpha));
        paint.setTextAlign(Paint.Align.CENTER);
        paint.setTextSize(Math.max(dp(8), Math.min(dp(16), radius * 0.34f)));
        drawButtonLabel(canvas, control.getLabel(), cx, cy, radius, paint);
    }
"""

NEW = """        // CallofRecomp: a pressed look-while-holding button (FIRE) shows its
        // face following the finger inside a fixed ring, like the move stick.
        PointerState holder = pressed && lookWhileHoldingActions.contains(control.getActionId())
            ? pointerForControl(control.getId()) : null;
        if (holder != null) {
            paint.setStyle(Paint.Style.FILL);
            paint.setColor(withAlpha(Color.rgb(35, 35, 35), Math.round(alpha * 0.55f)));
            canvas.drawCircle(cx, cy, radius, paint);
            stroke.setColor(withAlpha(Color.rgb(220, 220, 220), alpha));
            canvas.drawCircle(cx, cy, radius, stroke);
            float dx = holder.lastX - cx, dy = holder.lastY - cy;
            float length = (float) Math.sqrt(dx * dx + dy * dy), max = radius * 0.45f;
            if (length > max) { dx *= max / length; dy *= max / length; }
            float face = radius * 0.72f;
            paint.setColor(withAlpha(Color.rgb(190, 190, 190), alpha));
            canvas.drawCircle(cx + dx, cy + dy, face, paint);
            canvas.drawCircle(cx + dx, cy + dy, face, stroke);
            paint.setColor(withAlpha(Color.WHITE, alpha));
            paint.setTextAlign(Paint.Align.CENTER);
            paint.setTextSize(Math.max(dp(8), Math.min(dp(16), face * 0.34f)));
            drawButtonLabel(canvas, control.getLabel(), cx + dx, cy + dy, face, paint);
            return;
        }
        paint.setStyle(Paint.Style.FILL);
        paint.setColor(withAlpha(pressed ? Color.rgb(190, 190, 190) : Color.rgb(105, 105, 105), alpha));
        canvas.drawCircle(cx, cy, radius, paint);
        stroke.setColor(withAlpha(Color.rgb(220, 220, 220), alpha));
        canvas.drawCircle(cx, cy, radius, stroke);
        paint.setColor(withAlpha(Color.WHITE, alpha));
        paint.setTextAlign(Paint.Align.CENTER);
        paint.setTextSize(Math.max(dp(8), Math.min(dp(16), radius * 0.34f)));
        drawButtonLabel(canvas, control.getLabel(), cx, cy, radius, paint);
    }
"""


ROUND = [
    # drawing the selection box
    ("""        float halfW = control.getWidth() * getWidth() * 0.5f;
        float halfH = control.getHeight() * getHeight() * 0.5f;
        float cx = control.getX() * getWidth();
        float cy = control.getY() * getHeight();
        output.set(""",
     """        float halfW = halfWidth(control), halfH = halfHeight(control);
        float cx = control.getX() * getWidth();
        float cy = control.getY() * getHeight();
        output.set("""),
    # touch area: the circle plus a margin for the finger
    ("""        float halfW = control.getWidth() * getWidth() * 0.5f;
        float halfH = control.getHeight() * getHeight() * 0.5f;
        float cx = control.getX() * getWidth();
        float cy = control.getY() * getHeight();
        if (control.getType() == RetroTouchControl.Type.BUTTON""",
     """        float halfW = halfWidth(control), halfH = halfHeight(control);
        float cx = control.getX() * getWidth();
        float cy = control.getY() * getHeight();
        if (control.getType() == RetroTouchControl.Type.BUTTON"""),
    ("            return nx * nx + ny * ny <= 1.15f;\n", "            return nx * nx + ny * ny <= 1.3f * 1.3f;\n"),
    ("            control.setPosition(nx, ny);\n", "            place(control, nx, ny);\n"),
    ("selected.scale(0.86f);\n", "{ selected.scale(0.86f); place(selected, selected.getX(), selected.getY()); }\n"),
    ("selected.scale(1.16f);\n", "{ selected.scale(1.16f); place(selected, selected.getX(), selected.getY()); }\n"),
    ("    private void controlRect(RetroTouchControl control, RectF output) {\n",
     """    private boolean isRound(RetroTouchControl control) {
        return control.getType() == RetroTouchControl.Type.BUTTON || control.getType() == RetroTouchControl.Type.MOVE_STICK;
    }

    private float halfWidth(RetroTouchControl control) {
        float half = control.getWidth() * getWidth() * 0.5f;
        return isRound(control) ? Math.min(half, control.getHeight() * getHeight() * 0.5f) : half;
    }

    private float halfHeight(RetroTouchControl control) {
        float half = control.getHeight() * getHeight() * 0.5f;
        return isRound(control) ? Math.min(half, control.getWidth() * getWidth() * 0.5f) : half;
    }

    /** Keeps what is drawn inside the view, so a round control can touch any border. */
    private void place(RetroTouchControl control, float x, float y) {
        if (getWidth() <= 0 || getHeight() <= 0) return;
        float marginX = Math.min(0.5f, halfWidth(control) / getWidth());
        float marginY = Math.min(0.5f, halfHeight(control) / getHeight());
        control.setPosition(clamp(x, marginX, 1.0f - marginX), clamp(y, marginY, 1.0f - marginY));
    }

    private void controlRect(RetroTouchControl control, RectF output) {
"""),
]
PATCHES = {
    'RetroTouchView': [(OLD, NEW)] + ROUND,
    'RetroTouchControl': [("""        this.x = clamp(x, width * 0.5f, 1.0f - width * 0.5f);
        this.y = clamp(y, height * 0.5f, 1.0f - height * 0.5f);
""", """        this.x = clamp(x, 0.0f, 1.0f);  // the view, which knows the pixels, keeps it inside
        this.y = clamp(y, 0.0f, 1.0f);
""")],
    'RetroTouchLayout': [('MAX_BUTTONS = 16;', 'MAX_BUTTONS = 32;'), ('at most 16 buttons', 'at most 32 buttons')],
}


def patched_sources(deps: Path) -> dict:
    """Class name -> patched source of every class in CLASSES."""
    result = {}
    with zipfile.ZipFile(deps / SOURCE_ZIP) as z:
        for name in CLASSES:
            text = z.read(f'{MEMBER}{name}.java').decode('utf-8').replace('\r\n', '\n')
            for old, new in PATCHES[name]:
                if text.count(old) != 1:
                    raise RuntimeError(f'Unexpected {name} source: the patch does not apply: {old[:60]!r}')
                text = text.replace(old, new, 1)
            result[name] = text
    return result


def replace_classes(jar: Path, compiled: Path) -> None:
    """Rewrite jar with every patched class (and its inner classes) taken from compiled/."""
    def ours(name: str) -> bool:
        stem = name.rsplit('/', 1)[-1].removesuffix('.class').split('$')[0]
        return name.startswith('com/ast/retrotouch/') and stem in CLASSES
    with zipfile.ZipFile(jar) as src:
        entries = [(i, src.read(i)) for i in src.infolist()]
    new = {p.relative_to(compiled).as_posix(): p.read_bytes() for p in compiled.rglob('*.class')}
    new = {name: data for name, data in new.items() if ours(name)}
    for name in CLASSES:
        if f'com/ast/retrotouch/{name}.class' not in new:
            raise RuntimeError(f'patched {name} did not compile')
    with zipfile.ZipFile(jar, 'w', zipfile.ZIP_DEFLATED) as out:
        for info, data in entries:
            if not ours(info.filename):
                out.writestr(info, data)
        for name, data in sorted(new.items()):
            out.writestr(name, data)
