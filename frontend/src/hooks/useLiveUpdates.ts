import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import {
  liveUpdatesUrl,
  type BootstrapProgress,
  type LiveEvent,
  type MlProgress,
  type ModeResponse,
} from "../api/client";
import { throttle } from "../throttle";

const MIN_DELAY_MS = 1_000;
const MAX_DELAY_MS = 30_000;
// At the fastest demo speed new data arrives every few seconds: reload at most this often.
const MIN_RELOAD_MS = 3_000;

/**
 * Keeps a WebSocket open on /api/ws and turns backend events into query invalidations.
 * Reconnects automatically with exponential backoff (and jitter) when the link drops.
 */
export function useLiveUpdates(): {
  connected: boolean;
  bootstrap: BootstrapProgress | null;
  mlProgress: MlProgress | null;
} {
  const queryClient = useQueryClient();
  const [connected, setConnected] = useState(false);
  // Progress of the demo history generation, while it runs.
  const [bootstrap, setBootstrap] = useState<BootstrapProgress | null>(null);
  // Progress of the ML jobs (first training, backfill, retraining), while they run.
  const [mlProgress, setMlProgress] = useState<MlProgress | null>(null);

  useEffect(() => {
    let socket: WebSocket | null = null;
    let retryTimer: ReturnType<typeof setTimeout> | undefined;
    let attempt = 0;
    let disposed = false;
    const reloadData = throttle(() => {
      void queryClient.invalidateQueries({ queryKey: ["aggregate"] });
      void queryClient.invalidateQueries({ queryKey: ["status"] });
      // New actuals complete the forecast chart; the forecast job may have scored a new day.
      void queryClient.invalidateQueries({ queryKey: ["ml"] });
    }, MIN_RELOAD_MS);
    const reloadMl = throttle(() => {
      void queryClient.invalidateQueries({ queryKey: ["ml"] });
    }, MIN_RELOAD_MS);

    const onEvent = (event: LiveEvent) => {
      switch (event.type) {
        case "data_updated":
          setBootstrap(null);
          reloadData.call();
          break;
        case "refresh_failed":
          setBootstrap(null);
          void queryClient.invalidateQueries({ queryKey: ["status"] });
          break;
        case "refresh_started":
          void queryClient.invalidateQueries({ queryKey: ["status"] });
          break;
        case "bootstrap_progress": {
          const { type: _type, ...progress } = event;
          setBootstrap(progress);
          break;
        }
        case "ml_progress": {
          const { type: _type, ...progress } = event;
          setMlProgress(progress.done < progress.total ? progress : null);
          if (progress.done >= progress.total) reloadMl.call();
          break;
        }
        case "forecast_issued":
        case "model_trained":
        case "model_promoted":
        case "ml_alert":
          reloadMl.call();
          break;
        case "config_changed": {
          const { type: _type, ...config } = event;
          queryClient.setQueryData<ModeResponse>(["mode"], config);
          void queryClient.invalidateQueries({ queryKey: ["status"] });
          void queryClient.invalidateQueries({ queryKey: ["aggregate"] });
          break;
        }
        default:
          break;
      }
    };

    const connect = () => {
      socket = new WebSocket(liveUpdatesUrl());
      socket.onopen = () => {
        if (attempt > 0) {
          // Events may have been missed while disconnected: reload everything.
          void queryClient.invalidateQueries();
        }
        attempt = 0;
        setConnected(true);
      };
      socket.onmessage = (message) => {
        try {
          onEvent(JSON.parse(String(message.data)) as LiveEvent);
        } catch {
          /* ignore malformed messages */
        }
      };
      socket.onclose = () => {
        setConnected(false);
        if (disposed) return;
        const delay = Math.min(MAX_DELAY_MS, MIN_DELAY_MS * 2 ** attempt);
        attempt += 1;
        retryTimer = setTimeout(connect, delay * (0.75 + Math.random() * 0.5));
      };
    };

    connect();
    return () => {
      disposed = true;
      clearTimeout(retryTimer);
      reloadData.cancel();
      reloadMl.cancel();
      socket?.close();
    };
  }, [queryClient]);

  return { connected, bootstrap, mlProgress };
}
