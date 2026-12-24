"""Small, exact patch of the pinned RetroTouch 1.0.0-beta.4 RetroTouchView.

Look-while-holding buttons (FIRE) draw like the move stick while pressed:
the ring stays in place and the button face follows the finger (clamped to
the ring), so aiming with FIRE is visible. Input handling is unchanged: the
finger keeps the button it started on, and dragging over other buttons does
not trigger them. The build compiles only this class and replaces it in the
AAR's classes.jar; anything other than the exact upstream source fails.
"""
from pathlib import Path
import zipfile

SOURCE_ZIP = 'RetroTouch/source/RetroTouch-1.0.0-beta.4-source.zip'
MEMBER = 'RetroTouch-1.0.0-beta.4/retrotouch/src/main/java/com/ast/retrotouch/RetroTouchView.java'
CLASS_PREFIX = 'com/ast/retrotouch/RetroTouchView'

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


def patched_source(deps: Path) -> str:
    with zipfile.ZipFile(deps / SOURCE_ZIP) as z:
        text = z.read(MEMBER).decode('utf-8').replace('\r\n', '\n')
    start = text.index('    private void drawButton(Canvas canvas, RetroTouchControl control) {')
    if text.count(OLD) != 1 or text.index(OLD) < start:
        raise RuntimeError('Unexpected RetroTouchView source: the FIRE knob patch does not apply')
    return text.replace(OLD, NEW, 1)


def replace_classes(jar: Path, compiled: Path) -> None:
    """Rewrite jar with every RetroTouchView*.class taken from compiled/."""
    with zipfile.ZipFile(jar) as src:
        entries = [(i, src.read(i)) for i in src.infolist()]
    new = {p.relative_to(compiled).as_posix(): p.read_bytes()
           for p in compiled.rglob('*.class') if p.relative_to(compiled).as_posix().startswith(CLASS_PREFIX)}
    if f'{CLASS_PREFIX}.class' not in new:
        raise RuntimeError('patched RetroTouchView did not compile')
    with zipfile.ZipFile(jar, 'w', zipfile.ZIP_DEFLATED) as out:
        for info, data in entries:
            if not info.filename.startswith(CLASS_PREFIX):
                out.writestr(info, data)
        for name, data in sorted(new.items()):
            out.writestr(name, data)
