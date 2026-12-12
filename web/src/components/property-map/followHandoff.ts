// fork addition: carries a follow request to the next camera's live view,
// which mounts fresh when the live view switches camera

const EXPIRES_MS = 30_000;

type PendingFollow = { camera: string; objectId: string; at: number };

let pending: PendingFollow | undefined;

/** Ask the live view of a camera to follow an object once it opens. */
export function requestFollow(camera: string, objectId: string) {
  pending = { camera, objectId, at: Date.now() };
}

/** The object a camera's live view was asked to follow, if any. */
export function pendingFollow(camera: string): string | undefined {
  if (
    !pending ||
    pending.camera !== camera ||
    Date.now() - pending.at > EXPIRES_MS
  ) {
    return undefined;
  }

  return pending.objectId;
}

/** Forget a camera's follow request once its live view has taken it. */
export function clearFollow(camera: string) {
  if (pending?.camera === camera) {
    pending = undefined;
  }
}
