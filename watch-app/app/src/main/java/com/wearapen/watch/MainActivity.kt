package com.wearapen.watch

import android.content.Context
import android.hardware.SensorManager
import android.os.Bundle
import android.view.KeyEvent
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.wear.compose.material.Button
import androidx.wear.compose.material.MaterialTheme
import androidx.wear.compose.material.Text
import kotlinx.coroutines.delay

private const val PREFS_NAME = "wearapen_prefs"
private const val PREF_HOST = "host"
private const val PREF_PORT = "port"
private const val PREF_HZ = "hz"
private const val DEFAULT_PORT = "8765"
private const val DEFAULT_HZ = 60

/**
 * The entire watch app: connect to the computer app, stream orientation +
 * pen state while a session is running, show minimal status. All the
 * interesting logic (calibration, mapping, rendering) lives on the
 * computer -- this activity is intentionally thin.
 */
class MainActivity : ComponentActivity() {

    private lateinit var sensorManager: SensorManager
    private lateinit var streamer: RotationVectorStreamer
    private lateinit var streamClient: StreamClient

    // Toggled by double-tap (in Compose) or a physical button (onKeyDown below).
    // Held outside Compose state so a hardware key event can reach it directly.
    private val penDown = mutableStateOf(false)
    private val sessionActive = mutableStateOf(false)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        sensorManager = getSystemService(Context.SENSOR_SERVICE) as SensorManager
        val prefs = getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)

        setContent {
            val view = LocalView.current

            var host by remember { mutableStateOf(prefs.getString(PREF_HOST, "") ?: "") }
            var port by remember { mutableStateOf(prefs.getString(PREF_PORT, DEFAULT_PORT) ?: DEFAULT_PORT) }
            var hz by remember { mutableStateOf(prefs.getInt(PREF_HZ, DEFAULT_HZ)) }
            var connectionState by remember {
                mutableStateOf(StreamClient.ConnectionState.DISCONNECTED)
            }
            var sentPerSecond by remember { mutableStateOf(0) }

            streamClient = remember {
                StreamClient(onStateChange = { connectionState = it })
            }
            val sentCounter = remember { intArrayOf(0) }
            streamer = remember {
                RotationVectorStreamer(sensorManager) { t, w, x, y, z ->
                    if (sessionActive.value) {
                        streamClient.send(Sample(t, w, x, y, z, penDown.value))
                        sentCounter[0]++
                    }
                }
            }

            // Keep the screen on while a session is active -- otherwise Wear OS's
            // screen timeout interrupts sensor delivery mid-stroke. Traded off
            // against battery deliberately; only while actively streaming.
            view.keepScreenOn = sessionActive.value

            LaunchedEffect(Unit) {
                while (true) {
                    delay(1000)
                    sentPerSecond = sentCounter[0]
                    sentCounter[0] = 0
                }
            }

            WearApenScreen(
                host = host,
                onHostChange = { host = it; prefs.edit().putString(PREF_HOST, it).apply() },
                port = port,
                onPortChange = { port = it; prefs.edit().putString(PREF_PORT, it).apply() },
                hz = hz,
                onHzChange = {
                    hz = it
                    prefs.edit().putInt(PREF_HZ, it).apply()
                },
                connectionState = connectionState,
                sessionActive = sessionActive.value,
                penDown = penDown.value,
                sentPerSecond = sentPerSecond,
                onToggleSession = {
                    if (sessionActive.value) {
                        sessionActive.value = false
                        streamer.stop()
                        streamClient.disconnect()
                    } else {
                        val url = "ws://$host:$port"
                        streamClient.connect(url)
                        streamer.start(hz)
                        sessionActive.value = true
                        penDown.value = false
                    }
                },
                onDoubleTap = { penDown.value = !penDown.value },
            )
        }
    }

    /** Physical button (e.g. the customizable side button) as an alternate pen trigger. */
    override fun onKeyDown(keyCode: Int, event: KeyEvent?): Boolean {
        if (sessionActive.value && keyCode == KeyEvent.KEYCODE_STEM_1) {
            penDown.value = !penDown.value
            return true
        }
        return super.onKeyDown(keyCode, event)
    }

    override fun onDestroy() {
        super.onDestroy()
        if (sessionActive.value && ::streamer.isInitialized && ::streamClient.isInitialized) {
            streamer.stop()
            streamClient.disconnect()
        }
    }
}

@Composable
private fun WearApenScreen(
    host: String,
    onHostChange: (String) -> Unit,
    port: String,
    onPortChange: (String) -> Unit,
    hz: Int,
    onHzChange: (Int) -> Unit,
    connectionState: StreamClient.ConnectionState,
    sessionActive: Boolean,
    penDown: Boolean,
    sentPerSecond: Int,
    onToggleSession: () -> Unit,
    onDoubleTap: () -> Unit,
) {
    MaterialTheme {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(12.dp)
                .pointerInput(sessionActive) {
                    if (sessionActive) {
                        detectTapGestures(onDoubleTap = { onDoubleTap() })
                    }
                },
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.Center,
        ) {
            Text(
                text = "WearAPen",
                fontSize = 14.sp,
                textAlign = TextAlign.Center,
            )

            if (!sessionActive) {
                HostPortEditor(host, onHostChange, port, onPortChange)
                HzPicker(hz, onHzChange)
            } else {
                Text(
                    text = connectionState.name,
                    fontSize = 12.sp,
                    textAlign = TextAlign.Center,
                )
                Text(
                    text = if (penDown) "PEN DOWN" else "pen up",
                    fontSize = 16.sp,
                    textAlign = TextAlign.Center,
                )
                Text(
                    text = "$sentPerSecond /s",
                    fontSize = 10.sp,
                    textAlign = TextAlign.Center,
                )
                Text(
                    text = "double-tap or side button = toggle pen",
                    fontSize = 8.sp,
                    textAlign = TextAlign.Center,
                )
            }

            Button(onClick = onToggleSession) {
                Text(if (sessionActive) "Stop" else "Start", fontSize = 12.sp)
            }
        }
    }
}

@Composable
private fun HostPortEditor(
    host: String,
    onHostChange: (String) -> Unit,
    port: String,
    onPortChange: (String) -> Unit,
) {
    // Tapping either field focuses it and opens Wear OS's own on-screen
    // keyboard (Wear OS 3+ offers a keyboard, handwriting, and voice input
    // picker) -- no phone-side remote-input handoff needed.
    Text(text = "computer host : port", fontSize = 8.sp, textAlign = TextAlign.Center)
    Row(
        horizontalArrangement = Arrangement.spacedBy(4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        BasicTextField(
            value = host,
            onValueChange = onHostChange,
            singleLine = true,
            textStyle = TextStyle(color = Color.White, fontSize = 11.sp, textAlign = TextAlign.Center),
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
            cursorBrush = SolidColor(Color.White),
            modifier = Modifier
                .width(72.dp)
                .background(Color.DarkGray)
                .border(1.dp, Color.Gray)
                .padding(4.dp),
        )
        Text(":", fontSize = 12.sp)
        BasicTextField(
            value = port,
            onValueChange = onPortChange,
            singleLine = true,
            textStyle = TextStyle(color = Color.White, fontSize = 11.sp, textAlign = TextAlign.Center),
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
            cursorBrush = SolidColor(Color.White),
            modifier = Modifier
                .width(48.dp)
                .background(Color.DarkGray)
                .border(1.dp, Color.Gray)
                .padding(4.dp),
        )
    }
}

@Composable
private fun HzPicker(hz: Int, onHzChange: (Int) -> Unit) {
    Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
        listOf(50, 60, 100).forEach { candidate ->
            Button(onClick = { onHzChange(candidate) }) {
                Text(
                    text = "${candidate}Hz" + if (candidate == hz) " *" else "",
                    fontSize = 9.sp,
                )
            }
        }
    }
}
