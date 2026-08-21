package com.wearapen.watch

/**
 * One raw TYPE_ROTATION_VECTOR reading plus the locally-detected pen state.
 * Deliberately dumb: no filtering, no fusion, no calibration -- that all
 * happens on the computer. [w] is decoded from the sensor's own x/y/z
 * convention when the device doesn't report it directly; that's format
 * decoding, not processing.
 */
data class Sample(
    val timestampMs: Long,
    val qw: Float,
    val qx: Float,
    val qy: Float,
    val qz: Float,
    val penDown: Boolean,
) {
    /** Compact hand-built JSON -- avoids pulling in a JSON dependency for five numeric fields. */
    fun toJson(): String =
        "{\"t\":$timestampMs,\"qw\":$qw,\"qx\":$qx,\"qy\":$qy,\"qz\":$qz,\"pen\":$penDown}"
}
