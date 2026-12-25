//! Typed boundary for embedding the Windows client in a desktop Companion.
//!
//! This module intentionally defines contracts only. It does not start a
//! Brain, capture a frame, install input hooks, or execute a task. The actual
//! service implementation must enforce ConsentDecision before constructing
//! or initializing any capture-capable Client.

use serde::{Deserialize, Serialize};

/// User authorization is deny-by-default. Closing the disclosure dialog,
/// losing the UI connection, or failing to obtain an explicit confirmation
/// must be treated as Denied.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, Default)]
#[serde(tag = "decision", rename_all = "snake_case")]
pub enum ConsentDecision {
    #[default]
    Denied,
    Granted(ConsentGrant),
}

/// Evidence passed by the UI only after an affirmative user action.
/// The service implementation must validate that the disclosure shown to
/// the user matches the requested capture scope and Brain recipient.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ConsentGrant {
    pub disclosure_id: String,
    pub capture_scope: CaptureScope,
    pub brain_recipient: String,
    pub confirmed_at_unix_ms: u64,
}

/// What may be shared. A future implementation must not silently widen scope.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "kind", content = "target", rename_all = "snake_case")]
pub enum CaptureScope {
    PrimaryDisplay,
    NamedApplication(String),
}

/// Application-service lifecycle, deliberately separate from consent.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, Default)]
#[serde(rename_all = "snake_case")]
pub enum ServiceState {
    #[default]
    Stopped,
    AwaitingConsent,
    Starting,
    Ready,
    Running,
    UserTakeover,
    Stopping,
    Error,
}

/// Commands accepted by the future embedded service. Task submission is not
/// itself authorization to capture or inject input.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "command", rename_all = "snake_case")]
pub enum ServiceCommand {
    SubmitTask { task: String },
    Stop,
    TakeOver,
    Shutdown,
}

/// Stable, UI-neutral events. UI text/localization belongs in Companion.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "event", rename_all = "snake_case")]
pub enum ServiceEvent {
    StateChanged { state: ServiceState },
    ConsentRequired { disclosure_id: String, capture_scope: CaptureScope, brain_recipient: String },
    TaskAccepted { task_id: String },
    TaskProgress { task_id: String, summary: String },
    TaskFinished { task_id: String, success: bool, summary: String },
    UserTookOver,
    Stopped,
    Failed { code: String, safe_message: String },
}

/// Validate lifecycle changes before a future service publishes them.
pub fn allows_transition(from: ServiceState, to: ServiceState) -> bool {
    use ServiceState::*;
    matches!(
        (from, to),
        (Stopped, AwaitingConsent)
            | (AwaitingConsent, Starting)
            | (AwaitingConsent, Stopped)
            | (Starting, Ready)
            | (Starting, Error)
            | (Starting, Stopping)
            | (Ready, Running)
            | (Ready, Stopping)
            | (Running, Ready)
            | (Running, UserTakeover)
            | (Running, Stopping)
            | (Running, Error)
            | (UserTakeover, Ready)
            | (UserTakeover, Stopping)
            | (UserTakeover, Error)
            | (Ready, Error)
            | (Error, Stopping)
            | (Stopping, Stopped)
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn consent_defaults_to_denied() {
        assert_eq!(ConsentDecision::default(), ConsentDecision::Denied);
    }

    #[test]
    fn consent_serializes_as_explicit_denial() {
        let json = serde_json::to_string(&ConsentDecision::default()).unwrap();
        assert_eq!(json, r#"{"decision":"denied"}"#);
    }

    #[test]
    fn capture_scope_is_explicit_and_cannot_be_implicitly_widened() {
        let scope = CaptureScope::NamedApplication("Notepad".into());
        let json = serde_json::to_string(&scope).unwrap();
        assert_eq!(json, r#"{"kind":"named_application","target":"Notepad"}"#);
        let decoded: CaptureScope = serde_json::from_str(&json).unwrap();
        assert_eq!(decoded, scope);
    }

    #[test]
    fn lifecycle_allows_consent_before_start_and_rejects_shortcuts() {
        assert!(allows_transition(ServiceState::Stopped, ServiceState::AwaitingConsent));
        assert!(allows_transition(ServiceState::AwaitingConsent, ServiceState::Starting));
        assert!(!allows_transition(ServiceState::Stopped, ServiceState::Starting));
        assert!(!allows_transition(ServiceState::AwaitingConsent, ServiceState::Running));
    }

    #[test]
    fn terminal_stop_requires_explicit_stopping_phase() {
        assert!(allows_transition(ServiceState::Stopping, ServiceState::Stopped));
        assert!(!allows_transition(ServiceState::Running, ServiceState::Stopped));
    }
}
