package app.codedamgi

import android.content.Intent
import android.net.Uri
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.viewModels
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.graphics.Color

class MainActivity : ComponentActivity() {
    private val model: AppModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (savedInstanceState == null) handleIntent(intent)
        setContent {
            MaterialTheme(colorScheme = Colors) { Root(model) }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleIntent(intent)
    }

    @Suppress("DEPRECATION")
    private fun handleIntent(i: Intent?) {
        when (i?.action) {
            Intent.ACTION_SEND -> {
                val type = i.type ?: ""
                if (type.startsWith("text")) {
                    val text = i.getStringExtra(Intent.EXTRA_TEXT) ?: return
                    model.download(text)
                    model.say("받기 시작했어요")
                } else {
                    (i.getParcelableExtra<Uri>(Intent.EXTRA_STREAM))?.let(model::importFile)
                }
            }
            Intent.ACTION_VIEW -> i.data?.let(model::importFile)
        }
    }
}

val Accent = Color(0xFF3D5AFE)

private val Colors = lightColorScheme(
    primary = Accent,
    secondary = Color(0xFF00BFA5),
    background = Color.White,
    surface = Color.White,
    surfaceVariant = Color(0xFFF1F3F8),
)

@Composable
private fun Root(model: AppModel) {
    var openId by rememberSaveable { mutableStateOf<String?>(null) }
    val items by model.items.collectAsState()
    val open = items.firstOrNull { it.id == openId }
    if (open != null) {
        BackHandler { openId = null }
        PlayerScreen(model, open, onBack = { openId = null })
    } else {
        LibraryScreen(model, onOpen = { openId = it.id })
    }
}
