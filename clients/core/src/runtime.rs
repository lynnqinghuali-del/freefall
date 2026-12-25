//! UI-neutral command and event contracts for the XiaoShen session runtime.
//!
//! This first increment deliberately does not own a desktop Client or expose
//! operating-system input. It establishes a typed boundary for the future GUI.
//! The session worker will be added in a later commit and will remain the sole
//! owner of Client, transports, capture, accessibility and input backends.

use std::time::{Duration, Instant};

use crate::session::Client;
use crate::transport::Transport;

use std::sync::mpsc::{
    self, Receiver, RecvTimeoutError, SendError, Sender, SyncSender, TryRecvError, TrySendError,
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
                | (Ready, UserTakeover)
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

/// Result of handling one runtime message.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum RuntimeMessageResult {
    Accepted { task_id: u64 },
    StateChanged(RuntimeState),
    Ignored,
    Rejected(RuntimeErrorCode),
    Shutdown,
}

/// Deterministic coordinator state owned by the future runtime worker.
///
/// This type deliberately does not own a Client or call operating-system APIs.
/// It validates session identity and lifecycle transitions before the worker
/// forwards accepted tasks to the Freefall session.
#[derive(Debug)]
pub struct RuntimeCore {
    session_id: SessionId,
    state: RuntimeState,
    next_task_id: u64,
    shutdown: bool,
}

impl RuntimeCore {
    pub fn new(session_id: impl Into<SessionId>) -> Self {
        Self {
            session_id: session_id.into(),
            state: RuntimeState::Idle,
            next_task_id: 1,
            shutdown: false,
        }
    }

    pub fn session_id(&self) -> &str {
        &self.session_id
    }

    pub fn state(&self) -> RuntimeState {
        self.state
    }

    pub fn is_shutdown(&self) -> bool {
        self.shutdown
    }

    /// Apply a state transition and return the resulting state. Invalid
    /// transitions leave the current state unchanged.
    pub fn transition(&mut self, next: RuntimeState) -> Result<RuntimeState, RuntimeErrorCode> {
        if self.shutdown {
            return Err(RuntimeErrorCode::InvalidTransition);
        }
        if !self.state.allows(next) {
            return Err(RuntimeErrorCode::InvalidTransition);
        }
        self.state = next;
        Ok(self.state)
    }

    pub fn handle_control(&mut self, control: RuntimeControl) -> RuntimeMessageResult {
        if self.shutdown {
            return RuntimeMessageResult::Ignored;
        }
        match control {
            RuntimeControl::Shutdown => {
                self.shutdown = true;
                self.state = RuntimeState::Stopped;
                RuntimeMessageResult::Shutdown
            }
            RuntimeControl::Stop { session_id } => {
                if session_id != self.session_id {
                    return RuntimeMessageResult::Rejected(RuntimeErrorCode::StaleSession);
                }
                if self.state == RuntimeState::Stopped {
                    return RuntimeMessageResult::Ignored;
                }
                self.state = RuntimeState::Stopped;
                RuntimeMessageResult::StateChanged(self.state)
            }
            RuntimeControl::TakeOver { session_id } => {
                if session_id != self.session_id {
                    return RuntimeMessageResult::Rejected(RuntimeErrorCode::StaleSession);
                }
                if !matches!(
                    self.state,
                    RuntimeState::Executing
                        | RuntimeState::Verifying
                        | RuntimeState::AwaitingPermission
                ) {
                    return RuntimeMessageResult::Ignored;
                }
                self.state = RuntimeState::UserTakeover;
                RuntimeMessageResult::StateChanged(self.state)
            }
        }
    }

    pub fn handle_command(&mut self, command: RuntimeCommand) -> RuntimeMessageResult {
        if self.shutdown || self.state == RuntimeState::Stopped {
            return RuntimeMessageResult::Rejected(RuntimeErrorCode::InvalidTransition);
        }
        match command {
            RuntimeCommand::SubmitTask { session_id, task } => {
                if session_id != self.session_id {
                    return RuntimeMessageResult::Rejected(RuntimeErrorCode::StaleSession);
                }
                if task.trim().is_empty() || self.state != RuntimeState::Ready {
                    return RuntimeMessageResult::Rejected(RuntimeErrorCode::InvalidTransition);
                }
                let task_id = self.next_task_id;
                let Some(next) = self.next_task_id.checked_add(1) else {
                    return RuntimeMessageResult::Rejected(RuntimeErrorCode::RuntimeFailure);
                };
                self.next_task_id = next;
                RuntimeMessageResult::Accepted { task_id }
            }
        }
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

/// Adapter implemented by the session owner. Implementations must keep
/// each method bounded and must not block waiting for task completion; the
/// runtime worker needs to keep polling the control channel for Stop/TakeOver.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum RuntimeSignal {
    UserTakeover,
    StopRequested,
}

pub trait RuntimeHandler: Send + 'static {
    fn initialize(&mut self) -> Result<(), String>;
    fn submit_task(&mut self, task_id: u64, task: &str) -> Result<(), String>;
    /// Advance the live session without blocking. Called frequently so user
    /// input and Brain events are observed while the worker remains responsive.
    fn tick(&mut self) -> Result<Option<RuntimeSignal>, String> { Ok(None) }
    fn take_over(&mut self) -> Result<(), String>;
    fn stop(&mut self) -> Result<(), String>;
    fn shutdown(&mut self) -> Result<(), String>;
}

/// Freefall session adapter. It owns the real Client on the Runtime worker
/// thread; the GUI never receives a Client or direct access to OS backends.
pub struct FreefallClientHandler<T: Transport> {
    client: Client<T>,
    start_timeout: Duration,
    last_capture: Instant,
    started: bool,
}

impl<T: Transport> FreefallClientHandler<T> {
    pub fn new(client: Client<T>, start_timeout: Duration) -> Self {
        Self { client, start_timeout, last_capture: Instant::now(), started: false }
    }
}

impl<T: Transport + Send + 'static> RuntimeHandler for FreefallClientHandler<T> {
    fn initialize(&mut self) -> Result<(), String> {
        self.client.start(self.start_timeout)?;
        self.client.capture_once()?;
        self.last_capture = Instant::now();
        self.started = true;
        Ok(())
    }

    fn submit_task(&mut self, _task_id: u64, task: &str) -> Result<(), String> {
        if !self.started || self.client.stopped() {
            return Err("session is not active".into());
        }
        self.client.send_text(task)
    }

    fn tick(&mut self) -> Result<Option<RuntimeSignal>, String> {
        if !self.started || self.client.stopped() {
            return Ok(None);
        }
        let decision = self.client.poll_user()?;
        match decision {
            crate::safety::Decision::Interrupt => return Ok(Some(RuntimeSignal::UserTakeover)),
            crate::safety::Decision::KillAll => return Ok(Some(RuntimeSignal::StopRequested)),
            crate::safety::Decision::Ignore => {}
        }
        let _ = self.client.pump(Duration::ZERO)?;
        if self.client.stopped() {
            return Ok(Some(RuntimeSignal::StopRequested));
        }
        if self.last_capture.elapsed() >= Duration::from_secs(1) {
            self.client.capture_once()?;
            self.last_capture = Instant::now();
        }
        Ok(None)
    }

    fn take_over(&mut self) -> Result<(), String> {
        let _ = self.client.release_input();
        Ok(())
    }

    fn stop(&mut self) -> Result<(), String> {
        let _ = self.client.release_input();
        Ok(())
    }

    fn shutdown(&mut self) -> Result<(), String> {
        let _ = self.client.release_input();
        self.started = false;
        Ok(())
    }
}

/// Single-threaded coordinator loop. Run this function on a dedicated worker
/// thread. The handler (and, in the next integration step, the Freefall Client
/// and OS backends) is exclusively owned by this thread.
pub fn run_worker<H: RuntimeHandler>(
    session_id: impl Into<SessionId>,
    channels: RuntimeChannels,
    mut handler: H,
) {
    use std::time::Duration;

    let RuntimeChannels {
        commands_rx,
        controls_rx,
        events_tx,
        ..
    } = channels;
    let mut core = RuntimeCore::new(session_id);
    let mut sequencer = EventSequencer::new();
    let worker_session_id = core.session_id().to_owned();

    let emit = |sequencer: &mut EventSequencer, event: RuntimeEvent| {
        let Ok(envelope) = sequencer.wrap(worker_session_id.clone(), event) else {
            return;
        };
        // Event delivery is deliberately non-blocking. A disconnected or
        // slow UI must never stall control polling.
        let _ = try_emit(&events_tx, envelope);
    };

    if core.transition(RuntimeState::Connecting).is_ok() {
        emit(&mut sequencer, RuntimeEvent::StateChanged {
            state: RuntimeState::Connecting,
        });
    }

    match handler.initialize() {
        Ok(()) => {
            if core.transition(RuntimeState::Ready).is_ok() {
                emit(&mut sequencer, RuntimeEvent::StateChanged {
                    state: RuntimeState::Ready,
                });
            }
        }
        Err(message) => {
            let _ = core.transition(RuntimeState::Error);
            emit(&mut sequencer, RuntimeEvent::Error {
                code: RuntimeErrorCode::RuntimeFailure,
                message,
            });
            let _ = handler.shutdown();
            return;
        }
    }

    loop {
        // Advance the Freefall session and safety monitor before accepting
        // more work. Implementations must keep tick non-blocking.
        match handler.tick() {
            Err(message) => {
                let _ = handler.stop();
                let _ = handler.shutdown();
                emit(&mut sequencer, RuntimeEvent::Error {
                    code: RuntimeErrorCode::RuntimeFailure,
                    message,
                });
                break;
            }
            Ok(Some(RuntimeSignal::UserTakeover)) => {
                if let Err(message) = handler.take_over() {
                    let _ = handler.stop();
                    emit(&mut sequencer, RuntimeEvent::Error {
                        code: RuntimeErrorCode::RuntimeFailure,
                        message,
                    });
                    break;
                }
                let _ = core.transition(RuntimeState::UserTakeover);
                emit(&mut sequencer, RuntimeEvent::UserTookOver);
                emit(&mut sequencer, RuntimeEvent::StateChanged {
                    state: RuntimeState::UserTakeover,
                });
            }
            Ok(Some(RuntimeSignal::StopRequested)) => {
                let _ = handler.stop();
                let _ = core.transition(RuntimeState::Stopped);
                emit(&mut sequencer, RuntimeEvent::Stopped);
                break;
            }
            Ok(None) => {}
        }

        // Always drain lifecycle controls before accepting another task.
        match controls_rx.try_recv() {
            Ok(control) => {
                let result = core.handle_control(control);
                match result {
                    RuntimeMessageResult::StateChanged(RuntimeState::UserTakeover) => {
                        if let Err(message) = handler.take_over() {
                            let _ = core.transition(RuntimeState::Error);
                            emit(&mut sequencer, RuntimeEvent::Error {
                                code: RuntimeErrorCode::RuntimeFailure,
                                message,
                            });
                            let _ = handler.stop();
                            break;
                        }
                        emit(&mut sequencer, RuntimeEvent::UserTookOver);
                        emit(&mut sequencer, RuntimeEvent::StateChanged {
                            state: RuntimeState::UserTakeover,
                        });
                    }
                    RuntimeMessageResult::StateChanged(RuntimeState::Stopped) => {
                        let stop_result = handler.stop();
                        if let Err(message) = stop_result {
                            emit(&mut sequencer, RuntimeEvent::Error {
                                code: RuntimeErrorCode::RuntimeFailure,
                                message,
                            });
                        }
                        emit(&mut sequencer, RuntimeEvent::Stopped);
                        break;
                    }
                    RuntimeMessageResult::Shutdown => {
                        let stop_result = handler.stop();
                        let shutdown_result = handler.shutdown();
                        if let Err(message) = stop_result.and(shutdown_result) {
                            emit(&mut sequencer, RuntimeEvent::Error {
                                code: RuntimeErrorCode::RuntimeFailure,
                                message,
                            });
                        }
                        emit(&mut sequencer, RuntimeEvent::Stopped);
                        return;
                    }
                    RuntimeMessageResult::Rejected(code) => emit(&mut sequencer, RuntimeEvent::Error {
                        code,
                        message: "control rejected".into(),
                    }),
                    _ => {}
                }
            }
            Err(TryRecvError::Disconnected) => {
                let _ = handler.stop();
                let _ = handler.shutdown();
                return;
            }
            Err(TryRecvError::Empty) => {}
        }

        match commands_rx.recv_timeout(Duration::from_millis(10)) {
            Ok(command) => {
                let task = match &command {
                    RuntimeCommand::SubmitTask { task, .. } => task.clone(),
                };
                match core.handle_command(command) {
                RuntimeMessageResult::Accepted { task_id } => {
                    if core.transition(RuntimeState::Planning).is_err() {
                        emit(&mut sequencer, RuntimeEvent::Error {
                            code: RuntimeErrorCode::InvalidTransition,
                            message: "cannot enter planning state".into(),
                        });
                        continue;
                    }
                    emit(&mut sequencer, RuntimeEvent::StateChanged {
                        state: RuntimeState::Planning,
                    });
                    match handler.submit_task(task_id, &task) {
                        Ok(()) => {
                            emit(&mut sequencer, RuntimeEvent::TaskAccepted { task_id });
                            let _ = core.transition(RuntimeState::Ready);
                            emit(&mut sequencer, RuntimeEvent::StateChanged {
                                state: RuntimeState::Ready,
                            });
                        }
                        Err(message) => {
                            let _ = core.transition(RuntimeState::Error);
                            emit(&mut sequencer, RuntimeEvent::Error {
                                code: RuntimeErrorCode::RuntimeFailure,
                                message,
                            });
                            let _ = handler.stop();
                            break;
                        }
                    }
                }
                RuntimeMessageResult::Rejected(code) => emit(&mut sequencer, RuntimeEvent::Error {
                    code,
                    message: "task rejected".into(),
                }),
                _ => {}
                }
            }
            Err(RecvTimeoutError::Timeout) => {}
            Err(RecvTimeoutError::Disconnected) => {
                let _ = handler.stop();
                let _ = handler.shutdown();
                return;
            }
        }
    }

    let _ = handler.shutdown();
}

#[cfg(test)]
mod tests {
    use super::*;

    #[derive(Clone, Default)]
    struct FakeHandler {
        submitted: std::sync::Arc<std::sync::Mutex<Vec<(u64, String)>>>,
        stopped: std::sync::Arc<std::sync::atomic::AtomicBool>,
        shutdown: std::sync::Arc<std::sync::atomic::AtomicBool>,
    }

    impl RuntimeHandler for FakeHandler {
        fn initialize(&mut self) -> Result<(), String> {
            Ok(())
        }

        fn submit_task(&mut self, task_id: u64, task: &str) -> Result<(), String> {
            self.submitted
                .lock()
                .map_err(|_| "fake handler lock poisoned".to_string())?
                .push((task_id, task.to_owned()));
            Ok(())
        }

        fn take_over(&mut self) -> Result<(), String> {
            Ok(())
        }

        fn stop(&mut self) -> Result<(), String> {
            self.stopped.store(true, std::sync::atomic::Ordering::SeqCst);
            Ok(())
        }

        fn shutdown(&mut self) -> Result<(), String> {
            self.shutdown.store(true, std::sync::atomic::Ordering::SeqCst);
            Ok(())
        }
    }

    #[test]
    fn worker_forwards_task_payload_and_stops_handler() {
        use std::sync::atomic::Ordering;
        use std::thread;

        let channels = RuntimeChannels::new(2, 16);
        let command_tx = channels.commands_tx.clone();
        let control_tx = channels.controls_tx.clone();
        let event_rx = channels.events_rx;
        let handler = FakeHandler::default();
        let submitted = handler.submitted.clone();
        let stopped = handler.stopped.clone();
        let shutdown = handler.shutdown.clone();

        let worker = thread::spawn(move || run_worker("worker-session", channels, handler));

        let mut saw_ready = false;
        for _ in 0..4 {
            if let Ok(event) = event_rx.recv_timeout(std::time::Duration::from_secs(1)) {
                if event.event == (RuntimeEvent::StateChanged { state: RuntimeState::Ready }) {
                    saw_ready = true;
                    break;
                }
            }
        }
        assert!(saw_ready, "worker did not publish Ready");

        try_submit(
            &command_tx,
            RuntimeCommand::SubmitTask {
                session_id: "worker-session".into(),
                task: "inspect a document".into(),
            },
        )
        .unwrap();

        let deadline = std::time::Instant::now() + std::time::Duration::from_secs(2);
        loop {
            let accepted = submitted
                .lock()
                .map(|items| items.iter().any(|(_, task)| task == "inspect a document"))
                .unwrap_or(false);
            if accepted {
                break;
            }
            assert!(std::time::Instant::now() < deadline, "task was not forwarded");
            thread::sleep(std::time::Duration::from_millis(5));
        }

        send_control(
            &control_tx,
            RuntimeControl::Stop {
                session_id: "worker-session".into(),
            },
        )
        .unwrap();
        worker.join().unwrap();

        assert!(stopped.load(Ordering::SeqCst));
        assert!(shutdown.load(Ordering::SeqCst));
    }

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
    fn runtime_core_rejects_stale_session_commands() {
        let mut core = RuntimeCore::new("active");
        core.transition(RuntimeState::Connecting).unwrap();
        core.transition(RuntimeState::Ready).unwrap();
        assert_eq!(
            core.handle_command(RuntimeCommand::SubmitTask {
                session_id: "old".into(),
                task: "do work".into(),
            }),
            RuntimeMessageResult::Rejected(RuntimeErrorCode::StaleSession)
        );
    }

    #[test]
    fn runtime_core_only_accepts_nonempty_tasks_when_ready() {
        let mut core = RuntimeCore::new("s1");
        assert_eq!(
            core.handle_command(RuntimeCommand::SubmitTask {
                session_id: "s1".into(),
                task: "do work".into(),
            }),
            RuntimeMessageResult::Rejected(RuntimeErrorCode::InvalidTransition)
        );
        core.transition(RuntimeState::Connecting).unwrap();
        core.transition(RuntimeState::Ready).unwrap();
        assert_eq!(
            core.handle_command(RuntimeCommand::SubmitTask {
                session_id: "s1".into(),
                task: "   ".into(),
            }),
            RuntimeMessageResult::Rejected(RuntimeErrorCode::InvalidTransition)
        );
        assert_eq!(
            core.handle_command(RuntimeCommand::SubmitTask {
                session_id: "s1".into(),
                task: "do work".into(),
            }),
            RuntimeMessageResult::Accepted { task_id: 1 }
        );
    }

    #[test]
    fn runtime_core_takeover_and_stop_are_idempotent() {
        let mut core = RuntimeCore::new("s1");
        core.transition(RuntimeState::Connecting).unwrap();
        core.transition(RuntimeState::Ready).unwrap();
        core.transition(RuntimeState::Planning).unwrap();
        core.transition(RuntimeState::Executing).unwrap();
        assert_eq!(
            core.handle_control(RuntimeControl::TakeOver { session_id: "s1".into() }),
            RuntimeMessageResult::StateChanged(RuntimeState::UserTakeover)
        );
        assert_eq!(
            core.handle_control(RuntimeControl::TakeOver { session_id: "s1".into() }),
            RuntimeMessageResult::Ignored
        );
        assert_eq!(
            core.handle_control(RuntimeControl::Stop { session_id: "s1".into() }),
            RuntimeMessageResult::StateChanged(RuntimeState::Stopped)
        );
        assert_eq!(
            core.handle_control(RuntimeControl::Stop { session_id: "s1".into() }),
            RuntimeMessageResult::Ignored
        );
    }

    #[test]
    fn runtime_core_shutdown_is_terminal() {
        let mut core = RuntimeCore::new("s1");
        assert_eq!(
            core.handle_control(RuntimeControl::Shutdown),
            RuntimeMessageResult::Shutdown
        );
        assert!(core.is_shutdown());
        assert_eq!(
            core.handle_command(RuntimeCommand::SubmitTask {
                session_id: "s1".into(),
                task: "after shutdown".into(),
            }),
            RuntimeMessageResult::Rejected(RuntimeErrorCode::InvalidTransition)
        );
    }

    #[test]
    fn ready_session_can_enter_user_takeover() {
        assert!(RuntimeState::Ready.allows(RuntimeState::UserTakeover));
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
