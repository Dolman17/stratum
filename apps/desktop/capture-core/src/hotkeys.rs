use std::collections::HashMap;

/// The shortcuts a person can set, with the defaults from Settings.
pub const ACTIONS: [(&str, &str); 5] = [("record", "Ctrl+Alt+R"), ("pause", "Ctrl+Alt+P"), ("bookmark", "Ctrl+Alt+B"), ("capture", "Ctrl+Alt+N"), ("panel", "Ctrl+Alt+S")];

#[derive(Debug, Clone, PartialEq, serde::Serialize)]
pub struct Outcome {
    pub id: String,
    pub ok: bool,
    pub message: Option<String>,
}

/// Decide what to register. An empty shortcut is off. Two actions cannot share one.
pub fn plan(keys: &HashMap<String, String>) -> (Vec<(String, String)>, Vec<Outcome>) {
    let (mut wanted, mut refused) = (Vec::<(String, String)>::new(), Vec::new());
    for (id, _) in ACTIONS {
        let Some(text) = keys.get(id).map(|k| k.trim()).filter(|k| !k.is_empty()) else { continue };
        let parts: Vec<_> = text.split('+').collect();
        let problem = if !parts[..parts.len() - 1].iter().any(|p| matches!(*p, "Ctrl" | "Alt" | "Super")) {
            Some("Add Ctrl, Alt or the Windows key")
        } else if wanted.iter().any(|(_, k)| k.eq_ignore_ascii_case(text)) {
            Some("Used twice")
        } else {
            None
        };
        match problem {
            Some(message) => refused.push(Outcome { id: id.into(), ok: false, message: Some(message.into()) }),
            None => wanted.push((id.into(), text.into())),
        }
    }
    (wanted, refused)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn refuses_duplicates_and_plain_keys() {
        let keys = HashMap::from(
            [("record", "Ctrl+Alt+R"), ("pause", "ctrl+alt+r"), ("bookmark", "F9"), ("capture", ""), ("other", "Ctrl+Q")].map(|(a, b)| (a.to_string(), b.to_string())),
        );
        let (wanted, refused) = plan(&keys);
        assert_eq!(wanted, [("record".to_string(), "Ctrl+Alt+R".to_string())]);
        assert_eq!(refused.iter().map(|r| r.id.as_str()).collect::<Vec<_>>(), ["pause", "bookmark"]);
    }
}
