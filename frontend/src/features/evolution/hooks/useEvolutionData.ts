import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  approveEvolution,
  confirmMemory,
  createGuideline,
  createMemory,
  deleteMemory,
  editProfileSection,
  fetchEvolutions,
  fetchGuidelines,
  fetchMemories,
  fetchProfile,
  fetchProfileVersions,
  fetchReflections,
  fetchReflectionSettings,
  generateDailyReflectionNow,
  rebuildProfileNow,
  rejectEvolution,
  rollbackEvolution,
  submitFeedback,
  unlockProfileSection,
  updateGuideline,
  updateMemory,
  updateReflectionSettings,
} from '../api';
import type {
  EvolutionImportance,
  EvolutionStatus,
  GuidelineScope,
  GuidelineStatus,
  MemoryKind,
  ProfileSectionKey,
} from '../model';

export function useMemories(params: {
  q?: string;
  kind?: MemoryKind;
  section?: ProfileSectionKey;
}) {
  return useQuery({
    queryKey: ['memories', 'list', params],
    queryFn: ({ signal }) => fetchMemories(params, signal),
  });
}

export function useMemoryMutations() {
  const qc = useQueryClient();
  const invalidate = () => void qc.invalidateQueries({ queryKey: ['memories'] });
  return {
    create: useMutation({ mutationFn: createMemory, onSuccess: invalidate }),
    update: useMutation({
      mutationFn: (args: { id: string; content?: string; pinned?: boolean }) =>
        updateMemory(args.id, { content: args.content, pinned: args.pinned }),
      onSuccess: invalidate,
    }),
    confirm: useMutation({ mutationFn: confirmMemory, onSuccess: invalidate }),
    remove: useMutation({ mutationFn: deleteMemory, onSuccess: invalidate }),
  };
}

export function useProfile() {
  return useQuery({
    queryKey: ['profile', 'current'],
    queryFn: ({ signal }) => fetchProfile(signal),
  });
}

export function useProfileVersions(enabled: boolean) {
  return useQuery({
    queryKey: ['profile', 'versions'],
    queryFn: ({ signal }) => fetchProfileVersions(signal),
    enabled,
  });
}

export function useProfileMutations() {
  const qc = useQueryClient();
  const invalidate = () => void qc.invalidateQueries({ queryKey: ['profile'] });
  return {
    editSection: useMutation({
      mutationFn: (args: { key: ProfileSectionKey; body: string; baseVersion: number }) =>
        editProfileSection(args.key, { body: args.body, baseVersion: args.baseVersion }),
      onSuccess: invalidate,
    }),
    unlockSection: useMutation({ mutationFn: unlockProfileSection, onSuccess: invalidate }),
    rebuild: useMutation({ mutationFn: rebuildProfileNow, onSuccess: invalidate }),
  };
}

export function useGuidelines(status?: GuidelineStatus) {
  return useQuery({
    queryKey: ['guidelines', 'list', status ?? 'all'],
    queryFn: ({ signal }) => fetchGuidelines(status, signal),
  });
}

export function useGuidelineMutations() {
  const qc = useQueryClient();
  const invalidate = () => {
    void qc.invalidateQueries({ queryKey: ['guidelines'] });
    void qc.invalidateQueries({ queryKey: ['evolutions'] });
  };
  return {
    create: useMutation({
      mutationFn: (body: { scope: GuidelineScope; content: string }) => createGuideline(body),
      onSuccess: invalidate,
    }),
    update: useMutation({
      mutationFn: (args: { id: string; content?: string; status?: GuidelineStatus }) =>
        updateGuideline(args.id, { content: args.content, status: args.status }),
      onSuccess: invalidate,
    }),
  };
}

export function useEvolutions(params: {
  importance?: EvolutionImportance;
  status?: EvolutionStatus;
}) {
  return useQuery({
    queryKey: ['evolutions', 'list', params],
    queryFn: ({ signal }) => fetchEvolutions(params, signal),
  });
}

export function useEvolutionMutations() {
  const qc = useQueryClient();
  const invalidate = () => {
    void qc.invalidateQueries({ queryKey: ['evolutions'] });
    void qc.invalidateQueries({ queryKey: ['memories'] });
    void qc.invalidateQueries({ queryKey: ['profile'] });
    void qc.invalidateQueries({ queryKey: ['guidelines'] });
  };
  return {
    rollback: useMutation({ mutationFn: rollbackEvolution, onSuccess: invalidate }),
    approve: useMutation({ mutationFn: approveEvolution, onSuccess: invalidate }),
    reject: useMutation({ mutationFn: rejectEvolution, onSuccess: invalidate }),
  };
}

export function useReflections() {
  return useQuery({
    queryKey: ['reflections', 'list'],
    queryFn: ({ signal }) => fetchReflections(1, signal),
  });
}

export function useReflectionSettings() {
  const qc = useQueryClient();
  const query = useQuery({
    queryKey: ['reflections', 'settings'],
    queryFn: ({ signal }) => fetchReflectionSettings(signal),
  });
  const update = useMutation({
    mutationFn: updateReflectionSettings,
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['reflections', 'settings'] }),
  });
  const generateDaily = useMutation({
    mutationFn: generateDailyReflectionNow,
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['reflections', 'list'] }),
  });
  return { query, update, generateDaily };
}

export function useSubmitFeedback() {
  return useMutation({ mutationFn: submitFeedback });
}
