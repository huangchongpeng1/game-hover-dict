from game_hover_dict.hover_monitor import HoverStateMachine


def test_triggers_only_after_dwell_time():
    sm = HoverStateMachine(dwell_ms=400, move_tolerance_px=6)

    assert sm.update(100, 200, now_ms=0) is None
    assert sm.update(101, 201, now_ms=350) is None
    trigger = sm.update(101, 201, now_ms=410)
    assert trigger == (101, 201)

    # Does not re-trigger while still at the same spot
    assert sm.update(102, 201, now_ms=900) is None


def test_movement_resets_dwell_timer():
    sm = HoverStateMachine(dwell_ms=400, move_tolerance_px=6)
    sm.update(100, 100, now_ms=0)
    sm.update(100, 100, now_ms=300)

    # Move beyond tolerance resets timer
    assert sm.update(150, 100, now_ms=350) is None
    assert sm.update(150, 100, now_ms=700) is None
    assert sm.update(150, 100, now_ms=760) == (150, 100)


def test_disabled_or_excluded_rect_suppresses_trigger():
    sm = HoverStateMachine(dwell_ms=300, move_tolerance_px=6)
    sm.set_enabled(False)
    sm.update(10, 10, now_ms=0)
    assert sm.update(10, 10, now_ms=500) is None

    sm.set_enabled(True)
    sm.update(50, 50, now_ms=600, excluded_rects=[(40, 40, 100, 100)])
    assert sm.update(50, 50, now_ms=1000, excluded_rects=[(40, 40, 100, 100)]) is None
