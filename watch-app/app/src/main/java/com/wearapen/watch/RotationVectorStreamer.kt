package com.wearapen.watch

import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import kotlin.math.sqrt

/**
 * Reads TYPE_ROTATION_VECTOR at a configurable rate and hands raw
 * (timestamp, w, x, y, z) tuples to a callback. Nothing else: no
 * filtering, no smoothing, no calibration. Swappable/replaceable by design.
 */
class RotationVectorStreamer(
    private val sensorManager: SensorManager,
    private val onOrientation: (timestampMs: Long, w: Float, x: Float, y: Float, z: Float) -> Unit,
) : SensorEventListener {

    private val sensor: Sensor? = sensorManager.getDefaultSensor(Sensor.TYPE_ROTATION_VECTOR)

    val isAvailable: Boolean get() = sensor != null

    fun start(hz: Int) {
        val s = sensor ?: return
        val periodUs = 1_000_000 / hz.coerceAtLeast(1)
        sensorManager.registerListener(this, s, periodUs)
    }

    fun stop() {
        sensorManager.unregisterListener(this)
    }

    override fun onSensorChanged(event: SensorEvent) {
        val v = event.values
        val x = v[0]
        val y = v[1]
        val z = v[2]
        // Some devices omit the scalar component (only x,y,z reported); reconstruct
        // it from the sensor's own sin(theta/2)-axis convention -- this is decoding
        // the sample's own format, not fusion or calibration math.
        val w = if (v.size >= 4) v[3] else sqrt((1f - (x * x + y * y + z * z)).coerceAtLeast(0f))
        onOrientation(System.currentTimeMillis(), w, x, y, z)
    }

    override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) {}
}
