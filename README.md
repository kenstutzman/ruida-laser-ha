# Ruida Laser Controller for Home Assistant

Native, read-only Home Assistant integration for laser cutters with a Ruida
controller (tested protocol: RDC6442S/G, RDLC-V8.00). No MQTT broker or extra
daemon: Home Assistant polls the controller directly over UDP.

Protocol and job logic are ported from
[android-ruida-tv](https://github.com/kenstutzman/android-ruida-tv).

## Entities
| Entity | Notes |
|---|---|
| `sensor.laser_state` | offline / idle / running / paused / finished / aborted |
| `sensor.laser_progress` | % complete (see below); attributes show the source |
| `sensor.laser_elapsed_time`, `sensor.laser_time_remaining` | seconds |
| `sensor.laser_estimated_finish` | timestamp, while running |
| `sensor.laser_head_x`, `sensor.laser_head_y` | mm |
| `sensor.laser_last_job_time` | last finished job's run time |
| `sensor.laser_jobs_completed` | controller's lifetime job counter |
| `sensor.laser_laser_on_time` | lifetime laser-on hours |
| `sensor.laser_total_steps` | the loaded file's total steps (controller `06 20`, also the job fingerprint); attributes `current_step` (`06 21`), `file_progress` and `no_file_loaded` (`06 20` reads 1,000,000,000 with no file) |
| `binary_sensor.laser_running`, `binary_sensor.laser_online` | |
| `sensor.laser_status_bits` | diagnostic, disabled by default |

Events: `ruida_job_started`, `ruida_job_finished` (`run_seconds`, `job_count`),
`ruida_job_aborted` (`run_seconds`). See `examples/`.

### How % complete works
The controller has no reliable progress counter. When a job finishes normally,
its run time is stored (in `.storage/ruida.job_times.*`) under a fingerprint
that differs per loaded file (address `06 20`). The next run of the same file
gets a real % and time remaining. A file that has never run uses a 5-minute
default estimate (`progress` attribute `source: default_estimate`). If the
controller reports file progress (`06 21`), that is used instead.

## Install
1. Copy `custom_components/ruida` into your HA `config/custom_components/`
   (or add this repo to HACS as a custom repository).
2. Restart Home Assistant.
3. Settings → Devices & services → Add integration → **Ruida Laser Controller**.
   Enter `10.0.0.202`, name `Laser`, magic `88`.

## Network notes
- Controller listens on UDP **50200** and replies to UDP **40200**, so HA binds
  local port 40200. HA OS / supervised / Docker with `network_mode: host` are fine.
  Docker with bridged networking needs `-p 40200:40200/udp`.
- Polling is read-only and safe to run alongside RDWorks/LightBurn and the Fire TV
  app (they're on different hosts). Don't run another Ruida tool on the HA host itself,
  since it would also want port 40200.
- A powered-off laser shows as `offline`, not as an error.

Elapsed/remaining update every poll (2 s default). To keep the recorder lean,
exclude them:
```yaml
recorder:
  exclude:
    entities: [sensor.laser_elapsed_time, sensor.laser_time_remaining, sensor.laser_head_x, sensor.laser_head_y]
```
