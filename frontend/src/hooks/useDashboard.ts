import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { api } from "../api/client";

export function useDatasets() {
  return useQuery({ queryKey: ["datasets"], queryFn: api.datasets, staleTime: Infinity });
}

export function useAggregate(dataset?: string, metric?: string, days?: number) {
  return useQuery({
    queryKey: ["aggregate", dataset, metric, days],
    queryFn: () => api.aggregate(dataset!, metric!, days!),
    enabled: Boolean(dataset && metric && days),
    placeholderData: (prev) => prev,
  });
}

/** Status is polled every 2s while a refresh job runs; when it ends, data queries reload. */
export function useStatus() {
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: ["status"],
    queryFn: api.status,
    refetchInterval: (q) => (q.state.data?.refresh.running ? 2000 : false),
  });

  const running = query.data?.refresh.running ?? false;
  const wasRunning = useRef(running);
  useEffect(() => {
    if (wasRunning.current && !running) {
      void queryClient.invalidateQueries({ queryKey: ["aggregate"] });
    }
    wasRunning.current = running;
  }, [running, queryClient]);

  return query;
}

export function useRefresh() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: api.refresh,
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["status"] }),
  });
}

export function useDebounced<T>(value: T, delayMs = 300): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const id = setTimeout(() => setDebounced(value), delayMs);
    return () => clearTimeout(id);
  }, [value, delayMs]);
  return debounced;
}
