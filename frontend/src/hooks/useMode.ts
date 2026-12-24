import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, type DataMode, type DemoSettingsUpdate, type ModeResponse } from "../api/client";

export function useMode() {
  return useQuery({ queryKey: ["mode"], queryFn: api.mode });
}

/** Mutations returning the new mode configuration, which replaces the cached one. */
function useModeMutation<T>(fn: (arg: T) => Promise<ModeResponse>) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: (config) => {
      queryClient.setQueryData(["mode"], config);
      void queryClient.invalidateQueries({ queryKey: ["status"] });
    },
  });
}

export function useSetMode() {
  return useModeMutation((mode: DataMode) => api.setMode(mode));
}

export function useUpdateDemo() {
  return useModeMutation((update: DemoSettingsUpdate) => api.updateDemo(update));
}

export function useResetDemo() {
  return useModeMutation((seed: number | null) => api.resetDemo(seed));
}

export function useTriggerDrift() {
  return useMutation({ mutationFn: (family: string) => api.triggerDrift(family) });
}
