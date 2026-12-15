<script setup lang="ts">
import type { Provider } from '../api'
defineProps<{ id: Provider }>()
</script>

<template>
  <svg aria-hidden="true" fill="currentColor" viewBox="0 0 24 24" width="22" height="22">
    <path v-if="id === 'vidu'" d="M1.1 4h5.8l5.3 10.2L17.4 4H23l-9.1 16h-4Z"/>
    <path v-else fill-rule="evenodd" d="M1 3h6l6.7 9L7 21H1l6.8-9ZM15.3 10.3l-2.4-3.2L16 3h6ZM15.3 13.7l-2.4 3.2L16 21h6Z"/>
  </svg>
</template>
