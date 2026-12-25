//! Rust side of the versioned JSONL protocol used by the Python voice worker.
//! Serialization only: process management and microphone access are not wired yet.
use serde::{Deserialize, Serialize};

pub const PROTOCOL_VERSION: u16 = 1;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct WorkerRequest {
    pub version: u16,
    pub request_id: String,
    #[serde(flatten)]
    pub command: WorkerCommand,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "command", rename_all = "snake_case")]
pub enum WorkerCommand {
    Start { stt: String, language: String },
    Stop,
    Shutdown,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct WorkerEventEnvelope {
    pub version: u16,
    #[serde(flatten)]
    pub event: WorkerEvent,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "event", rename_all = "snake_case")]
pub enum WorkerEvent {
    Ready,
    State { state: String },
    Transcript {
        request_id: Option<String>,
        text: String,
        #[serde(rename = "final")]
        final_result: bool,
    },
    Error {
        request_id: Option<String>,
        code: String,
        message: String,
    },
    Stopped { request_id: Option<String> },
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ProtocolError {
    UnsupportedVersion,
    InvalidRequestId,
    InvalidSttSpec,
    InvalidLanguage,
}

impl WorkerRequest {
    pub fn validate(&self) -> Result<(), ProtocolError> {
        if self.version != PROTOCOL_VERSION {
            return Err(ProtocolError::UnsupportedVersion);
        }
        if self.request_id.is_empty() || self.request_id.len() > 128 {
            return Err(ProtocolError::InvalidRequestId);
        }
        if let WorkerCommand::Start { stt, language } = &self.command {
            if stt.is_empty() || stt.len() > 256 {
                return Err(ProtocolError::InvalidSttSpec);
            }
            if language.is_empty() || language.len() > 16 {
                return Err(ProtocolError::InvalidLanguage);
            }
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn start_request_matches_python_jsonl_shape() {
        let request = WorkerRequest {
            version: PROTOCOL_VERSION,
            request_id: "r-1".into(),
            command: WorkerCommand::Start {
                stt: "fake:你好小深".into(),
                language: "zh".into(),
            },
        };
        request.validate().unwrap();
        let json = serde_json::to_string(&request).unwrap();
        assert!(json.contains(r#""command":"start""#));
        assert!(json.contains(r#""stt":"fake:你好小深""#));
        let decoded: WorkerRequest = serde_json::from_str(&json).unwrap();
        assert_eq!(decoded, request);
    }

    #[test]
    fn transcript_event_matches_python_jsonl_shape() {
        let event = WorkerEventEnvelope {
            version: PROTOCOL_VERSION,
            event: WorkerEvent::Transcript {
                request_id: Some("r-1".into()),
                text: "打开记事本".into(),
                final_result: true,
            },
        };
        let json = serde_json::to_string(&event).unwrap();
        assert!(json.contains(r#""event":"transcript""#));
        assert!(json.contains(r#""final":true"#));
        let decoded: WorkerEventEnvelope = serde_json::from_str(&json).unwrap();
        assert_eq!(decoded, event);
    }

    #[test]
    fn rejects_bad_version_and_empty_request_id() {
        let mut request = WorkerRequest {
            version: 9,
            request_id: "r".into(),
            command: WorkerCommand::Stop,
        };
        assert_eq!(request.validate(), Err(ProtocolError::UnsupportedVersion));
        request.version = PROTOCOL_VERSION;
        request.request_id.clear();
        assert_eq!(request.validate(), Err(ProtocolError::InvalidRequestId));
        request.request_id = "r".into();
        request.command = WorkerCommand::Start {
            stt: "fake:ok".into(),
            language: "".into(),
        };
        assert_eq!(request.validate(), Err(ProtocolError::InvalidLanguage));
    }
}
