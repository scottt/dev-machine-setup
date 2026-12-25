def zero_counters:
  .map_loss == 0 and .ring_loss == 0 and .unmatched_returns == 0
  and (.reader_ends_without_start | type == "number" and . >= 0)
  and .failed_reader_begins == 0 and .replaced_starts == 0
  and .readers_without_end == 0 and .readers_discarded_at_close == 0
  and .output_dropped == 0 and .invalid_records == 0
  and .read_begin_without_return == false and .checkpoint_without_return == false;

def spans_in_capture:
  .start_ns as $start | .end_ns as $end
  | ($start | type == "number") and ($end | type == "number") and $start < $end
  and (.events | type == "array" and length > 0)
  and all(.events[];
    (.kind == "reader" or .kind == "checkpoint" or .kind=="entry")
    and (.start_ns | type == "number") and (.end_ns | type == "number")
    and $start <= .start_ns and (if .kind=="entry" then .start_ns == .end_ns else .start_ns < .end_ns end) and .end_ns <= $end);

def expected_spans:
  ([.events[] | select(.kind == "checkpoint")] | sort_by(.start_ns)) as $checkpoints
  | ($checkpoints | map(.source)) == ["auto", "unattributed", "close"]
  and all($checkpoints[]; .mode == "passive" and .result == "ok")
  and $checkpoints[0].end_ns <= $checkpoints[1].start_ns
  and $checkpoints[1].end_ns <= $checkpoints[2].start_ns
  and any(.events[];
    .kind == "reader" and .end_ns - .start_ns >= 300000000
    and .start_ns <= $checkpoints[0].start_ns and .end_ns >= $checkpoints[0].end_ns
    and .end_ns <= $checkpoints[1].start_ns);

length == 1 and (.[0] |
  .role == "fixture" and (.stop == "target_changed" or .stop == "duration")
  and ([.events[] | select(.kind=="entry")] | length)==3
  and zero_counters and spans_in_capture and expected_spans)
