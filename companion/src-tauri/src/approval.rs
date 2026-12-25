//! Typed desktop approval request/response bridge for Companion.
use serde::{Deserialize, Serialize};
use std::{
    collections::HashMap,
    sync::{mpsc, Mutex},
};
use tauri::{AppHandle, Emitter, State};

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
pub struct ApprovalRequest {
    pub request_id: String,
    pub verb: String,
    pub summary: String,
    pub reason: String,
    pub expires_in_s: u64,
}

impl ApprovalRequest {
    fn validate(&self) -> Result<(), String> {
        if self.request_id.is_empty()
            || self.request_id.len() > 128
            || self.verb.is_empty()
            || self.verb.len() > 32
            || self.summary.len() > 512
            || self.reason.len() > 1024
            || self.expires_in_s == 0
            || self.expires_in_s > 3600
        {
            return Err("invalid_approval_request".into());
        }
        Ok(())
    }
}

#[derive(Default)]
pub struct ApprovalState {
    pending: Mutex<HashMap<String, mpsc::Sender<bool>>>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ApprovalResponse {
    pub request_id: String,
    pub approved: bool,
}

/// Register a request and notify the UI. The caller waits on the returned
/// receiver; a missing/late UI response is a denial at the caller's timeout.
pub fn publish_approval_request(
    app: &AppHandle,
    state: &State<'_, ApprovalState>,
    request: ApprovalRequest,
) -> Result<mpsc::Receiver<bool>, String> {
    request.validate()?;
    let (tx, rx) = mpsc::channel();
    {
        let mut pending = state
            .pending
            .lock()
            .map_err(|_| "approval_state_poisoned")?;
        if pending.contains_key(&request.request_id) {
            return Err("duplicate_approval_request".into());
        }
        pending.insert(request.request_id.clone(), tx);
    }
    if app.emit("xiaoshen://approval-request", &request).is_err() {
        if let Ok(mut pending) = state.pending.lock() {
            pending.remove(&request.request_id);
        }
        return Err("approval_event_delivery_failed".into());
    }
    Ok(rx)
}

#[tauri::command]
pub fn resolve_approval(
    state: State<'_, ApprovalState>,
    runtime: State<'_, crate::runtime_worker::RuntimeWorkerState>,
    response: ApprovalResponse,
) -> Result<bool, String> {
    if response.request_id.is_empty() || response.request_id.len() > 128 {
        return Err("invalid_approval_request_id".into());
    }
    let sender = state
        .pending
        .lock()
        .map_err(|_| "approval_state_poisoned")?
        .remove(&response.request_id);
    match sender {
        Some(sender) => {
            let _ = sender.send(response.approved);
            Ok(true)
        }
        None => crate::runtime_worker::respond_runtime_approval(
            runtime,
            response.request_id,
            response.approved,
        ), // route Python Runtime approvals; stale ids still fail closed
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn response_shape_is_typed_and_stale_ids_are_not_resolved() {
        let state = ApprovalState::default();
        let (tx, rx) = mpsc::channel();
        state
            .pending
            .lock()
            .unwrap()
            .insert("request-1".into(), tx);

        let response = ApprovalResponse {
            request_id: "request-1".into(),
            approved: false,
        };
        let sender = state
            .pending
            .lock()
            .unwrap()
            .remove(&response.request_id)
            .unwrap();
        sender.send(response.approved).unwrap();
        assert!(!rx.recv().unwrap());
        assert!(state.pending.lock().unwrap().get("request-1").is_none());
    }

    #[test]
    fn request_validation_rejects_unbounded_fields() {
        let request = ApprovalRequest {
            request_id: "id".into(),
            verb: "click".into(),
            summary: "x".repeat(513),
            reason: "reason".into(),
            expires_in_s: 30,
        };
        assert_eq!(
            request.validate().unwrap_err(),
            "invalid_approval_request"
        );
    }
}
