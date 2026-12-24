type ExperienceEvidence = {
  experience_years: number;
  preferred_experience_years?: number;
  is_senior?: boolean;
};

export type ExperienceGroup = "all" | "known" | "unknown";

/** No required or preferred minimum could be read from the posting. */
export function isExperienceUnknown(job: ExperienceEvidence): boolean {
  return job.experience_years < 0 && (job.preferred_experience_years ?? -1) < 0;
}

export function exceedsExperienceLimit(job: ExperienceEvidence, maximumYears: number): boolean {
  // An unknown requirement is kept, unless the title itself is senior-level
  // (Senior, Lead, Manager, ...): a senior title is evidence the role is not
  // entry level. Required and preferred lower bounds both count.
  if (isExperienceUnknown(job)) return job.is_senior === true;
  return Math.max(job.experience_years, job.preferred_experience_years ?? -1) > maximumYears;
}

/** Separate group for postings whose experience requirement is unknown. */
export function inExperienceGroup(job: ExperienceEvidence, group: ExperienceGroup | undefined): boolean {
  if (!group || group === "all") return true;
  return group === "unknown" ? isExperienceUnknown(job) : !isExperienceUnknown(job);
}
