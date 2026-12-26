import cv2
import os
from smolagents import tool


@tool
def overlay_bubble_grid(panel_image_path: str, output_grid_path: str, divisions: int = 8,
                        frame_win_pct: str = "") -> str:
    """
    Overlays a numbered 0-100% ruler on a panel so bubble tails and boxes can be read off it.

    The ruler is a coordinate system, so it has to be the same one the lettering uses. Element
    percentages (`tail_tip_pct`, `rect_pct`, `center_pct`) are percentages of the FRAME, and the
    approved `_final.jpg` is the whole drawing - larger than the frame, the extra being bleed. Pass
    the panel's `frame_win_pct` and the ruler spans that window, so a number read off the grid is a
    number that can go straight into the manifest. Without it the grid covers the whole picture and
    the note says so, because the two systems differ by the bleed: a couple of points on an ordinary
    panel, fifteen or more on a band cut from a square drawing.

    Args:
        panel_image_path: The panel's `_final.jpg` (the whole drawing) - pass `frame_win_pct` then -
            or its `_preview.png`, which is already exactly the frame and needs no window.
        output_grid_path: Where to write the grid-annotated PNG.
        divisions: Grid lines per axis (default 8 -> 12.5% steps).
        frame_win_pct: The panel's `frame_win_pct` as "x0, y0, x1, y1", percent of the drawing.
            Omit when the source image is already the frame.
    """
    if not os.path.exists(panel_image_path):
        return f"Error: File not found: {panel_image_path}"

    img = cv2.imread(panel_image_path)
    if img is None:
        return f"Error: Unable to read image: {panel_image_path}"

    h, w = img.shape[:2]
    win = None
    if frame_win_pct.strip():
        try:
            win = [float(v) for v in frame_win_pct.replace("[", "").replace("]", "").split(",")]
            assert len(win) == 4 and win[2] > win[0] and win[3] > win[1]
        except (ValueError, AssertionError):
            return (f"Error: frame_win_pct must be \"x0, y0, x1, y1\" in percent of the drawing, "
                    f"not {frame_win_pct!r}.")
    else:
        win = [0.0, 0.0, 100.0, 100.0]
    wx0, wy0, wx1, wy1 = win

    def X(pct: float) -> int:
        return int(round((wx0 + pct / 100.0 * (wx1 - wx0)) / 100.0 * w))

    def Y(pct: float) -> int:
        return int(round((wy0 + pct / 100.0 * (wy1 - wy0)) / 100.0 * h))

    overlay = img.copy()
    if win != [0.0, 0.0, 100.0, 100.0]:
        # Everything the frame does not show is bleed: dim it, so "outside the panel" and "in the
        # corner of the panel" look different instead of being something to remember.
        overlay = (overlay.astype("int16") * 0.45).astype("uint8")
        overlay[Y(0):Y(100), X(0):X(100)] = img[Y(0):Y(100), X(0):X(100)]
        cv2.rectangle(overlay, (X(0), Y(0)), (X(100), Y(100)), (0, 0, 0), 4)
        cv2.rectangle(overlay, (X(0), Y(0)), (X(100), Y(100)), (0, 255, 255), 1)

    for i in range(1, divisions):
        pct = int(round((i / divisions) * 100))
        x, y = X(pct), Y(pct)
        cv2.line(overlay, (x, Y(0)), (x, Y(100)), (0, 0, 0), 2)
        cv2.line(overlay, (x, Y(0)), (x, Y(100)), (0, 255, 255), 1)
        cv2.line(overlay, (X(0), y), (X(100), y), (0, 0, 0), 2)
        cv2.line(overlay, (X(0), y), (X(100), y), (0, 255, 255), 1)
        for text, (tx, ty) in ((f"x:{pct}", (x + 3, Y(0) + 18)), (f"y:{pct}", (X(0) + 4, y - 4))):
            cv2.putText(overlay, text, (tx, ty), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 0, 0), 3)
            cv2.putText(overlay, text, (tx, ty), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 255, 255), 1)

    blended = cv2.addWeighted(overlay, 0.75, img, 0.25, 0)
    os.makedirs(os.path.dirname(output_grid_path) or ".", exist_ok=True)
    cv2.imwrite(output_grid_path, blended)
    if win == [0.0, 0.0, 100.0, 100.0]:
        return (f"Saved coordinate grid overlay to {output_grid_path}. WARNING: these percentages are "
                f"of the whole drawing. The manifest takes percentages of the FRAME - if this panel "
                f"has bleed (work_px larger than frame_px), put the grid on "
                f"pages/page_XX_panel_YY_preview.png instead, or pass the panel's frame_win_pct.")
    return (f"Saved coordinate grid overlay to {output_grid_path}. The ruler spans frame_win_pct "
            f"{win} of the drawing, so every percentage here is a percentage of the frame and belongs "
            f"in tail_tip_pct / rect_pct. The dimmed band outside the frame is bleed.")
