plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "io.github.marcinoktawian.ecookbook"
    compileSdk = 35

    defaultConfig {
        applicationId = "io.github.marcinoktawian.ecookbook"
        minSdk = 26
        // 34, not 35: 35 forces edge-to-edge drawing under the status bar, which the page doesn't expect.
        targetSdk = 34
        versionCode = (System.getenv("GITHUB_RUN_NUMBER") ?: "1").toInt()
        versionName = "1.0.${System.getenv("GITHUB_RUN_NUMBER") ?: "0"}"
    }

    // Updates install over the old app only when signed with the same key. CI passes it in from
    // repository secrets; without them the build falls back to a throwaway debug key.
    val keystore = System.getenv("ECOOKBOOK_KEYSTORE")
    signingConfigs {
        if (keystore != null) {
            create("release") {
                storeFile = file(keystore)
                storePassword = System.getenv("ECOOKBOOK_KEYSTORE_PASSWORD")
                keyAlias = "ecookbook"
                keyPassword = System.getenv("ECOOKBOOK_KEYSTORE_PASSWORD")
            }
        }
    }
    buildTypes {
        release {
            isMinifyEnabled = false
            signingConfig = signingConfigs.findByName("release") ?: signingConfigs.getByName("debug")
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
}
