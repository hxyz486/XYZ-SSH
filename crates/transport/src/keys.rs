/// Convert GPUI-compatible key names to VT bytes. Pass committed IME text only once.
pub fn key_bytes(
    key: &str,
    text: Option<&str>,
    ctrl: bool,
    alt: bool,
    shift: bool,
    application_cursor: bool,
) -> Vec<u8> {
    let modifier = 1 + u8::from(shift) + u8::from(alt) * 2 + u8::from(ctrl) * 4;
    let cursor = match key {
        "up" => 'A',
        "down" => 'B',
        "right" => 'C',
        "left" => 'D',
        "home" => 'H',
        "end" => 'F',
        "f1" => 'P',
        "f2" => 'Q',
        "f3" => 'R',
        "f4" => 'S',
        _ => '\0',
    };
    if cursor != '\0' {
        if modifier != 1 {
            return format!("\x1b[1;{modifier}{cursor}").into_bytes();
        }
        let prefix = if application_cursor || key.starts_with('f') {
            b'O'
        } else {
            b'['
        };
        return vec![27, prefix, cursor as u8];
    }
    let tilde = match key {
        "insert" => 2,
        "delete" => 3,
        "pageup" => 5,
        "pagedown" => 6,
        "f5" => 15,
        "f6" => 17,
        "f7" => 18,
        "f8" => 19,
        "f9" => 20,
        "f10" => 21,
        "f11" => 23,
        "f12" => 24,
        _ => 0,
    };
    if tilde != 0 {
        return if modifier == 1 {
            format!("\x1b[{tilde}~")
        } else {
            format!("\x1b[{tilde};{modifier}~")
        }
        .into_bytes();
    }
    let mut res = Vec::new();
    if alt {
        res.push(27)
    }
    match key {
        "escape" | "esc" => res.push(27),
        "enter" | "return" | "numpadenter" => res.push(13),
        "backspace" => res.push(if ctrl { 8 } else { 127 }),
        "tab" if shift => res.extend_from_slice(b"\x1b[Z"),
        "tab" => res.push(9),
        "space" | " " => res.push(if ctrl { 0 } else { 32 }),
        _ if ctrl => {
            let code = match key.as_bytes() {
                [c @ (b'a'..=b'z' | b'A'..=b'Z')] => c & 31,
                b"@" | b"2" | b"\x60" => 0,
                b"[" | b"3" => 27,
                b"\\" | b"4" => 28,
                b"]" | b"5" => 29,
                b"^" | b"6" => 30,
                b"_" | b"7" | b"-" => 31,
                b"?" | b"8" | b"/" if shift || key == "8" || key == "?" => 127,
                b"/" => 31,
                _ => return Vec::new(),
            };
            res.push(code)
        }
        _ => {
            if let Some(t) = text.filter(|s| !s.is_empty()) {
                res.extend_from_slice(t.as_bytes())
            } else if key.chars().count() == 1 {
                if shift {
                    res.extend_from_slice(key.to_ascii_uppercase().as_bytes())
                } else {
                    res.extend_from_slice(key.as_bytes())
                }
            } else {
                return Vec::new();
            }
        }
    }
    res
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn vt_keyboard() {
        for (key, flags, expected) in [
            ("up", 0, "\x1b[A"),
            ("left", 8, "\x1bOD"),
            ("right", 1, "\x1b[1;5C"),
            ("pageup", 0, "\x1b[5~"),
            ("f1", 0, "\x1bOP"),
            ("f12", 6, "\x1b[24;4~"),
            ("c", 1, "\x03"),
            ("space", 1, "\0"),
            ("backspace", 0, "\x7f"),
            ("enter", 0, "\r"),
            ("tab", 4, "\x1b[Z"),
            ("escape", 0, "\x1b"),
            ("a", 2, "\x1ba"),
            ("ctrl", 0, ""),
        ] {
            assert_eq!(
                key_bytes(
                    key,
                    None,
                    flags & 1 != 0,
                    flags & 2 != 0,
                    flags & 4 != 0,
                    flags & 8 != 0
                ),
                expected.as_bytes()
            );
        }
        assert_eq!(
            key_bytes("", Some("中文"), false, false, false, false),
            "中文".as_bytes()
        );
    }
}
