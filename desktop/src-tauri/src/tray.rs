//! Tray identifiers contain only a generation and an index. Treat status
//! changes as snapshots, never as authority to connect a new server.
use serde::Deserialize;
use tauri::{menu::MenuBuilder, AppHandle, Emitter};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Row {
    label: String,
    state: String,
    current: bool,
    active: bool,
}

fn title(row: &Row, i: usize) -> Result<String, String> {
    if row.label.chars().count() > 40 || row.label.chars().any(char::is_control) {
        return Err("invalid_request".into());
    }
    Ok(if row.label.trim().is_empty() {
        format!("服务器 {}", i + 1)
    } else {
        format!("{}. {}", i + 1, row.label.replace('&', "&&"))
    })
}
fn label(row: &Row, i: usize) -> Result<String, String> {
    let state = match row.state.as_str() {
        "online" => "已连接",
        "retry" => "重连中",
        "waiting" => "等待恢复",
        "idle" => "未连接",
        "admin" => "仅管理",
        "blocked" => "受限",
        "pending" => "连接中",
        _ => return Err("invalid_request".into()),
    };
    let name = title(row, i)?;
    Ok(format!(
        "{}{} · {state}",
        if row.current { "● " } else { "" },
        name
    ))
}
pub fn refresh(app: &AppHandle, generation: u32, rows: Vec<Row>) -> Result<(), String> {
    if rows.len() > 12 || generation == 0 {
        return Err("invalid_request".into());
    }
    let tray = app.tray_by_id("orbit-tray").ok_or("tray")?;
    let online = rows.iter().filter(|r| r.state == "online").count();
    let summary = format!("EasyTier Orbit · {online}/{} 台已连接", rows.len());
    let mut menu =
        MenuBuilder::new(app).text("open", format!("打开 · {online}/{} 台已连接", rows.len()));
    if !rows.is_empty() {
        menu = menu.separator();
    }
    for (i, row) in rows.iter().enumerate() {
        let item = label(row, i)?;
        menu = menu.text(format!("pick:{generation}:{i}"), &item);
        if row.active {
            menu = menu.text(
                format!("stop:{generation}:{i}"),
                format!("    断开 {}", title(row, i)?),
            );
        }
    }
    let menu = menu
        .separator()
        .text("disconnect", "断开所有服务器")
        .separator()
        .text("quit", "退出 EasyTier Orbit")
        .build()
        .map_err(|_| "tray")?;
    tray.set_menu(Some(menu)).map_err(|_| "tray")?;
    tray.set_tooltip(Some(summary))
        .map_err(|_| "tray".to_owned())
}

fn parse(id: &str) -> Option<(&str, u32, usize)> {
    let mut parts = id.split(':');
    let action = parts.next()?;
    let generation = parts.next()?.parse::<u32>().ok()?;
    let i = parts.next()?.parse::<usize>().ok()?;
    (matches!(action, "pick" | "stop") && generation != 0 && i < 12 && parts.next().is_none())
        .then_some((action, generation, i))
}

pub fn target(app: &AppHandle, id: &str) -> bool {
    let Some((action, generation, i)) = parse(id) else {
        return false;
    };
    let _ = app.emit_to("main", "tray-target", (action, generation, i));
    action == "pick"
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_valid_tray_targets_and_states() {
        assert_eq!(parse("pick:9:0"), Some(("pick", 9, 0)));
        assert_eq!(parse("stop:22:11"), Some(("stop", 22, 11)));
        for id in ["stop:0:1", "stop:4:12", "pick:1:2:3", "add:1:2", "stop:0"] {
            assert!(parse(id).is_none());
        }
        let mut row = Row {
            label: "A&B".into(),
            current: true,
            state: "online".into(),
            active: true,
        };
        assert_eq!(label(&row, 0).unwrap(), "● 1. A&&B · 已连接");
        row.label = "A · B".into();
        assert_eq!(title(&row, 0).unwrap(), "1. A · B");
        assert_ne!(title(&row, 0).unwrap(), title(&row, 1).unwrap());
        row.label = "A\nB".into();
        assert!(label(&row, 0).is_err());
    }
}
