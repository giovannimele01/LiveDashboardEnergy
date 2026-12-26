import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, ApiError, type ModelsResponse } from "../api/client";

// All the queries of the forecast page start with "ml": live events invalidate them together.

/** 409 = forecast not available (real data, ML disabled): retrying does not help. */
const retry = (failures: number, error: Error) =>
  !(error instanceof ApiError && error.status === 409) && failures < 1;

export function useModels() {
  return useQuery({ queryKey: ["ml", "models"], queryFn: api.models, retry });
}

export function useForecastSeries(days: number, enabled: boolean) {
  return useQuery({
    queryKey: ["ml", "forecast", days],
    queryFn: () => api.forecast(days),
    enabled,
    retry,
    placeholderData: (prev) => prev,
  });
}

export function useScores(enabled: boolean) {
  return useQuery({ queryKey: ["ml", "scores"], queryFn: api.scores, enabled, retry });
}

export function useChecks(enabled: boolean) {
  return useQuery({ queryKey: ["ml", "checks"], queryFn: api.checks, enabled, retry });
}

export function useAlerts(enabled: boolean) {
  return useQuery({ queryKey: ["ml", "alerts"], queryFn: api.alerts, enabled, retry });
}

/** The true drifts of the demo: fetched only when the comparison is switched on. */
export function useDetection(enabled: boolean) {
  return useQuery({ queryKey: ["ml", "detection"], queryFn: api.detection, enabled, retry });
}

export function usePromote() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: api.promote,
    onSuccess: (models) => {
      queryClient.setQueryData<ModelsResponse>(["ml", "models"], models);
      void queryClient.invalidateQueries({ queryKey: ["ml"] });
    },
  });
}
