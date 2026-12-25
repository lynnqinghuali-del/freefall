//! UI-neutral command and event contracts for the XiaoShen session runtime.
//!
//! This first increment deliberately does not own a desktop Client or expose
//! operating-system input. It establishes a typed boundary for the future GUI.
//! The session worker will be added in a later commit and will remain the sole
//! owner of Client, transports, capture, accessibility and input backends.

use std::sync::mpsc::{
    self, Receiver, SendError, Sender, SyncSender, TrySendError,
};

/// Stable identifier for one runtime session.
pub type SessionId = String;

/// Commands that may be queued behind ordinary backpressure.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum RuntimeCommand {
    /// Submit a natural-language task. This only queues intent; it grants no
    /// permission to operate the desktop.
    SubmitTask { session_id: SessionId, task: String },
}

/// Safety and lifecycle controls use a separate unbounded channel so a full
/// task queue cannot prevent Stop, TakeOver or Shutdown from being delivered.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum RuntimeControl {
    TakeOver { session_id: SessionId },
    Stop { session_id: SessionId },
    Shutdown,
}

/// Events emitted by the runtime for a UI or CLI adapter.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum RuntimeEvent {
    StateChanged { state: RuntimeState },
    TaskAccepted { task_id: u64 },
    UserTookOver,
    Stopped,
    Error { code: RuntimeErrorCode, message: String },
}

/// Errors are classified for UI handling; messages must not contain secrets.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RuntimeErrorCode {
    InvalidTransition,
    StaleSession,
    QueueClosed,
    RuntimeFailure,
}

/// Public lifecycle states. Permission states are separate from execution
/// states so a UI cannot confuse consent with a running task.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RuntimeState {
    Idle,
    Connecting,
    AwaitingDisclosure,
    Ready,
    Planning,
    AwaitingPermission,
    Executing,
    Verifying,
    UserTakeover,
    Stopped,
    Error,
}

impl RuntimeState {
    /// Return whether a state change is valid. Terminal states require a new
    /// session rather than silently resuming an old execution context.
    pub fn allows(self, next: Self) -> bool {
        use RuntimeState::*;
        matches!(
            (self, next),
            (Idle, Connecting)
                | (Idle, Stopped)
                | (Connecting, AwaitingDisclosure)
                | (Connecting, Ready)
                | (Connecting, Error)
                | (AwaitingDisclosure, Ready)
                | (AwaitingDisclosure, Stopped)
                | (AwaitingDisclosure, Error)
                | (Ready, Planning)
                | (Ready, Stopped)
                | (Planning, AwaitingPermission)
                | (Planning, Executing)
                | (Planning, Stopped)
                | (Planning, Error)
                | (AwaitingPermission, Executing)
                | (AwaitingPermission, Stopped)
                | (AwaitingPermission, UserTakeover)
                | (Executing, Verifying)
                | (Executing, UserTakeover)
                | (Executing, Stopped)
                | (Executing, Error)
                | (Verifying, Ready)
                | (Verifying, Planning)
                | (Verifying, UserTakeover)
                | (Verifying, Stopped)
                | (Verifying, Error)
                | (UserTakeover, Ready)
                | (UserTakeover, Stopped)
                | (UserTakeover, Error)
                | (Error, Stopped)
        )
    }
}

/// Monotonically numbered event envelope, scoped to a single session.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct EventEnvelope {
    pub session_id: SessionId,
    pub sequence: u64,
    pub event: RuntimeEvent,
}

/// The per-session event sequence space has been exhausted.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SequenceExhausted;

#[derive(Debug)]
pub struct EventSequencer {
    next: u64,
}

impl Default for EventSequencer {
    fn default() -> Self {
        Self { next: 1 }
    }
}

impl EventSequencer {
    pub fn new() -> Self {
        Self::default()
    }

    /// Allocate the next sequence number. Exhaustion is reported rather than
    /// reusing u64::MAX, which would violate the strictly increasing contract.
    pub fn wrap(
        &mut self,
        session_id: impl Into<SessionId>,
        event: RuntimeEvent,
    ) -> Result<EventEnvelope, SequenceExhausted> {
        let sequence = self.next;
        self.next = self.next.checked_add(1).ok_or(SequenceExhausted)?;
        Ok(EventEnvelope {
            session_id: session_id.into(),
            sequence,
            event,
        })
    }
}

/// Producer/consumer endpoints. Ordinary task submissions are bounded;
/// lifecycle controls cannot be blocked by ordinary queue saturation.
pub struct RuntimeChannels {
    pub commands_tx: SyncSender<RuntimeCommand>,
    pub commands_rx: Receiver<RuntimeCommand>,
    pub controls_tx: Sender<RuntimeControl>,
    pub controls_rx: Receiver<RuntimeControl>,
    pub events_tx: SyncSender<EventEnvelope>,
    pub events_rx: Receiver<EventEnvelope>,
}

impl RuntimeChannels {
    pub fn new(command_capacity: usize, event_capacity: usize) -> Self {
        let (commands_tx, commands_rx) = mpsc::sync_channel(command_capacity.max(1));
        let (controls_tx, controls_rx) = mpsc::channel();
        let (events_tx, events_rx) = mpsc::sync_channel(event_capacity.max(1));
        Self {
            commands_tx,
            commands_rx,
            controls_tx,
            controls_rx,
            events_tx,
            events_rx,
        }
    }
}

/// Non-blocking task submission for UI event handlers.
pub fn try_submit(
    tx: &SyncSender<RuntimeCommand>,
    command: RuntimeCommand,
) -> Result<(), TrySendError<RuntimeCommand>> {
    tx.try_send(command)
}

/// Attempt to publish an event without blocking the runtime worker. A full UI
/// event queue is surfaced to the adapter so it can coalesce progress events
/// or report a stalled consumer; it must never stall safety polling.
pub fn try_emit(
    tx: &SyncSender<EventEnvelope>,
    event: EventEnvelope,
) -> Result<(), TrySendError<EventEnvelope>> {
    tx.try_send(event)
}

/// Deliver a lifecycle control. The dedicated channel is not bounded by the
/// ordinary task queue.
pub fn send_control(
    tx: &Sender<RuntimeControl>,
    control: RuntimeControl,
) -> Result<(), SendError<RuntimeControl>> {
    tx.send(control)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn task_queue_is_bounded_and_reports_backpressure() {
        let channels = RuntimeChannels::new(1, 1);
        let command = RuntimeCommand::SubmitTask {
            session_id: "s1".into(),
            task: "open notepad".into(),
        };
        assert!(try_submit(&channels.commands_tx, command.clone()).is_ok());
        assert!(matches!(
            try_submit(&channels.commands_tx, command),
            Err(TrySendError::Full(_))
        ));
    }

    #[test]
    fn stop_is_deliverable_when_task_queue_is_full() {
        let channels = RuntimeChannels::new(1, 1);
        let command = RuntimeCommand::SubmitTask {
            session_id: "s1".into(),
            task: "ordinary task".into(),
        };
        try_submit(&channels.commands_tx, command).unwrap();

        send_control(
            &channels.controls_tx,
            RuntimeControl::Stop {
                session_id: "s1".into(),
            },
        )
        .unwrap();

        assert_eq!(
            channels.controls_rx.try_recv().unwrap(),
            RuntimeControl::Stop {
                session_id: "s1".into()
            }
        );
    }

    #[test]
    fn event_sequence_is_monotonic_and_session_scoped() {
        let mut seq = EventSequencer::new();
        let first = seq.wrap("s1", RuntimeEvent::Stopped).unwrap();
        let second = seq.wrap("s1", RuntimeEvent::UserTookOver).unwrap();
        assert_eq!(first.session_id, "s1");
        assert_eq!(first.sequence, 1);
        assert_eq!(second.sequence, 2);
    }

    #[test]
    fn default_sequencer_starts_at_one() {
        let mut seq = EventSequencer::default();
        assert_eq!(
            seq.wrap("s1", RuntimeEvent::Stopped).unwrap().sequence,
            1
        );
    }

    #[test]
    fn event_sequence_exhaustion_is_reported_without_reuse() {
        let mut seq = EventSequencer { next: u64::MAX };
        assert_eq!(seq.wrap("s1", RuntimeEvent::Stopped), Err(SequenceExhausted));
        assert_eq!(seq.wrap("s1", RuntimeEvent::Stopped), Err(SequenceExhausted));
    }

    #[test]
    fn full_event_queue_is_reported_without_blocking() {
        let channels = RuntimeChannels::new(1, 1);
        let event = EventSequencer::new()
            .wrap("s1", RuntimeEvent::Stopped)
            .unwrap();
        assert!(try_emit(&channels.events_tx, event.clone()).is_ok());
        assert!(matches!(
            try_emit(&channels.events_tx, event),
            Err(TrySendError::Full(_))
        ));
    }

    #[test]
    fn state_machine_rejects_unsafe_shortcuts() {
        assert!(RuntimeState::Ready.allows(RuntimeState::Planning));
        assert!(!RuntimeState::Idle.allows(RuntimeState::Executing));
        assert!(!RuntimeState::Stopped.allows(RuntimeState::Ready));
        assert!(!RuntimeState::AwaitingPermission.allows(RuntimeState::Verifying));
    }

    #[test]
    fn channel_capacity_is_never_zero() {
        let channels = RuntimeChannels::new(0, 0);
        let command = RuntimeCommand::SubmitTask {
            session_id: "s1".into(),
            task: "test".into(),
        };
        assert!(try_submit(&channels.commands_tx, command).is_ok());
    }
}
