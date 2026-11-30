plugins {
    kotlin("jvm")
}

java {
    sourceCompatibility = JavaVersion.VERSION_17
    targetCompatibility = JavaVersion.VERSION_17
}

kotlin { compilerOptions { jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17) } }

dependencies {
    // The Android app supplies onnxruntime-android (same API); tests use the desktop build.
    compileOnly("com.microsoft.onnxruntime:onnxruntime:1.20.0")
    testImplementation("com.microsoft.onnxruntime:onnxruntime:1.20.0")
    testImplementation(kotlin("test"))
}

tasks.test {
    useJUnitPlatform()
    systemProperty("models", rootProject.file("app/src/main/assets").absolutePath)
    providers.gradleProperty("audio").orNull?.let { systemProperty("audio", it) }
    maxHeapSize = "4g"
    testLogging { showStandardStreams = true }
}
