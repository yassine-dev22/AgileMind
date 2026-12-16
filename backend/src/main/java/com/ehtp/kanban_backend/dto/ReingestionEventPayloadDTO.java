package com.ehtp.kanban_backend.dto;

import java.util.Map;

public record ReingestionEventPayloadDTO(
        String eventType,
        String sourceType,
        Long projectId,
        Long sourceId,
        Map<String, Object> record
) {}
