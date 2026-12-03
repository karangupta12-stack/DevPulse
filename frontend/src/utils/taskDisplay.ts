export const formatTaskNumber = (number: number): string => `TASK-${number}`;

export const formatCompletedDate = (completedAt: string | null): string | null => {
  if (!completedAt) return null;

  const date = new Date(completedAt);
  if (Number.isNaN(date.getTime())) return null;

  return date.toLocaleDateString(undefined, {
    month: 'short',
    day: 'numeric',
  });
};
