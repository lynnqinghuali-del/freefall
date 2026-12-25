//! Voice lifecycle contract shared by the Tauri shell and the future
//! Freefall Python voice worker. This module does not open a microphone.
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum VoiceState {
    Disabled,
    Idle,
    RequestingPermission,
    Starting,
    Listening,
    Transcribing,
    Stopping,
    Error,
    Unavailable,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "command", rename_all = "snake_case")]
pub enum VoiceCommand {
    Enable,
    Disable,
    PermissionGranted,
    PermissionDenied,
    Started,
    SpeechDetected,
    TranscriptReady { text: String },
    Stop,
    Stopped,
    Failed { code: String, message: String },
    WorkerDisconnected,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "event", rename_all = "snake_case")]
pub enum VoiceEvent {
    StateChanged { state: VoiceState },
    Transcript { text: String, final_result: bool },
    Error { code: String, message: String },
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TransitionError {
    InvalidTransition,
}

pub fn transition(
    state: VoiceState,
    command: &VoiceCommand,
) -> Result<VoiceState, TransitionError> {
    use VoiceCommand::*;
    use VoiceState::*;
    let next = match (state, command) {
        (Disabled, Enable) => RequestingPermission,
        (Idle, Enable) => RequestingPermission,
        (RequestingPermission, PermissionGranted) => Starting,
        (RequestingPermission, PermissionDenied) => Disabled,
        (Starting, Started) => Listening,
        (Listening, SpeechDetected) => Transcribing,
        (Transcribing, TranscriptReady { .. }) => Listening,
        (Listening, Stop) | (Transcribing, Stop) | (Starting, Stop) => Stopping,
        (RequestingPermission, Stop) => Disabled,
        (Stopping, Stopped) => Disabled,
        (_, Failed { .. }) => Error,
        (_, WorkerDisconnected) => Unavailable,
        (Error, Enable) | (Unavailable, Enable) => RequestingPermission,
        (Error, Stop) | (Unavailable, Stop) => Stopping,
        _ => return Err(TransitionError::InvalidTransition),
    };
    Ok(next)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn microphone_requires_explicit_enable_and_permission() {
        assert_eq!(
            transition(VoiceState::Disabled, &VoiceCommand::Enable),
            Ok(VoiceState::RequestingPermission)
        );
        assert_eq!(
            transition(
                VoiceState::RequestingPermission,
                &VoiceCommand::PermissionGranted
            ),
            Ok(VoiceState::Starting)
        );
        assert_eq!(
            transition(
                VoiceState::RequestingPermission,
                &VoiceCommand::PermissionDenied
            ),
            Ok(VoiceState::Disabled)
        );
        assert_eq!(
            transition(VoiceState::Disabled, &VoiceCommand::Started),
            Err(TransitionError::InvalidTransition)
        );
    }

    #[test]
    fn listening_and_transcription_can_be_stopped() {
        assert_eq!(
            transition(VoiceState::Listening, &VoiceCommand::SpeechDetected),
            Ok(VoiceState::Transcribing)
        );
        assert_eq!(
            transition(VoiceState::Transcribing, &VoiceCommand::Stop),
            Ok(VoiceState::Stopping)
        );
        assert_eq!(
            transition(VoiceState::Stopping, &VoiceCommand::Stopped),
            Ok(VoiceState::Disabled)
        );
    }

    #[test]
    fn worker_failure_and_disconnect_fail_closed() {
        assert_eq!(
            transition(VoiceState::Listening, &VoiceCommand::WorkerDisconnected),
            Ok(VoiceState::Unavailable)
        );
        assert_eq!(
            transition(VoiceState::Unavailable, &VoiceCommand::Enable),
            Ok(VoiceState::RequestingPermission)
        );
        assert_eq!(
            transition(
                VoiceState::Starting,
                &VoiceCommand::Failed {
                    code: "device_error".into(),
                    message: "device unavailable".into(),
                }
            ),
            Ok(VoiceState::Error)
        );
    }

    #[test]
    fn transcript_event_does_not_start_desktop_execution() {
        let next = transition(
            VoiceState::Transcribing,
            &VoiceCommand::TranscriptReady {
                text: "打开记事本".into(),
            },
        );
        assert_eq!(next, Ok(VoiceState::Listening));
    }
}
