import cv2, glob, time


def load_ref(path):
    """Load one empty reference image as a blurred grayscale array."""
    img = cv2.imread(path, cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise ValueError(f"Could not read reference image: {path}")
    return cv2.GaussianBlur(img, (11, 11), 0)


def load_refs(folder="empty_refs"):
    """Load every .jpg in a folder as a reference. All must be the same size."""
    refs = [load_ref(p) for p in sorted(glob.glob(f"{folder}/*.jpg"))]
    if not refs:
        raise ValueError(f"No reference images found in {folder}/")
    if len({r.shape for r in refs}) > 1:
        raise ValueError(f"Reference images in {folder}/ are not all the same size")
    return refs


def changed_fraction(img, ref, pixel_thresh=30):
    """Fraction of pixels that differ from the reference by more than pixel_thresh."""
    return (cv2.absdiff(ref, img) > pixel_thresh).mean()


def is_occupied(path, refs, area_frac=0.01):
    """Return True if the photo differs from every empty reference."""
    H, W = refs[0].shape  # shape is (height, width); resize wants (width, height)
    img = cv2.imread(path, cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise ValueError(f"Could not read image: {path}")
    img = cv2.resize(img, (W, H))
    img = cv2.GaussianBlur(img, (11, 11), 0)
    best = min(changed_fraction(img, r) for r in refs)  # closest empty reference
    return best > area_frac


def main():
    try:
        refs = load_refs("empty_refs")
    except ValueError as e:
        raise SystemExit(e)

    occupied = 0
    empty = 0
    timings = []
    empty_timings = []
    occupied_timings = []

    for p in sorted(glob.glob("./*.jpg")):
        start = time.perf_counter()
        result = is_occupied(p, refs)
        elapsed = time.perf_counter() - start

        if result:
            occupied += 1
            occupied_timings.append(elapsed)
            print(p, "OCCUPIED")
        else:
            empty += 1
            empty_timings.append(elapsed)
            print(p, "EMPTY")
        print("Elapsed time:", elapsed)
        timings.append(elapsed)

    print(f"Occupied: {occupied}, Empty: {empty}")
    print(f"Avg time: {sum(timings)/len(timings) if timings else 0:.3f}s")
    print(
        f"Avg empty time: {sum(empty_timings)/len(empty_timings) if empty_timings else 0:.3f}s"
    )
    print(
        f"Avg occupied time: {sum(occupied_timings)/len(occupied_timings) if occupied_timings else 0:.3f}s"
    )


if __name__ == "__main__":
    main()
