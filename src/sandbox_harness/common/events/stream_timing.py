"""Payload-free, process-local streaming latency measurements."""
from sandbox_harness.common.observability.observability import event, telemetry

STAGES=frozenset({"upstream_gap","upstream_wait","gateway_observe","gateway_send",
                  "progress_write","redis_publish","runtime_ack"})


def record_stage(stage, seconds, *, outcome="success", request_id=""):
    """Record bounded histograms. Only slow stages emit individual diagnostics."""
    if stage not in STAGES:
        raise ValueError("unknown_stream_stage")
    recorder=telemetry()
    if recorder is None:
        return
    ms=max(0.0,seconds*1000)
    recorder.record_operation("stream."+stage,ms,outcome)
    if ms>=250:
        event("stream.stage.slow",phase=stage,duration_ms=round(ms,3),outcome=outcome,
              model_request_id=request_id or None)
