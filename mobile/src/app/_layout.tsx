import React, { useEffect } from 'react';
import { Platform, View } from 'react-native';
import { Stack, usePathname, useRouter } from 'expo-router';
import { StatusBar } from 'expo-status-bar';
import { SafeAreaProvider } from 'react-native-safe-area-context';
import { ShareIntentProvider, useShareIntentContext } from 'expo-share-intent';
import { colors } from '../theme';

/** Bring Home to the front when the phone shares a link or photos to CardLens. */
function ShareIntentGate() {
  const { hasShareIntent } = useShareIntentContext();
  const pathname = usePathname();
  const router = useRouter();

  useEffect(() => {
    if (hasShareIntent && pathname !== '/') {
      router.dismissTo('/');
    }
  }, [hasShareIntent, pathname, router]);

  return null;
}

export default function RootLayout() {
  return (
    <ShareIntentProvider options={{ resetOnBackground: true, disabled: Platform.OS === 'web' }}>
      <SafeAreaProvider>
        <StatusBar style="light" />
        <ShareIntentGate />
        <View style={{ flex: 1, backgroundColor: colors.bg }}>
          <Stack
            screenOptions={{
              headerShown: false,
              contentStyle: { backgroundColor: colors.bg },
              animation: 'slide_from_right',
            }}
          >
            <Stack.Screen name="index" />
            <Stack.Screen name="results/[id]" />
            <Stack.Screen name="card/[analysisId]/[itemId]" />
          </Stack>
        </View>
      </SafeAreaProvider>
    </ShareIntentProvider>
  );
}
