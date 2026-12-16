package com.ehtp.kanban_backend.service;

import com.ehtp.kanban_backend.dto.ReingestionEventPayloadDTO;
import com.ehtp.kanban_backend.model.DecisionNote;
import com.ehtp.kanban_backend.model.Sprint;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.ApplicationEventPublisher;
import org.springframework.http.HttpEntity;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.scheduling.annotation.Async;
import org.springframework.stereotype.Service;
import org.springframework.transaction.event.TransactionPhase;
import org.springframework.transaction.event.TransactionalEventListener;
import org.springframework.web.client.RestTemplate;

import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.LinkedHashMap;
import java.util.Map;

@Service
public class ReingestionWebhookService {
    private static final Logger log = LoggerFactory.getLogger(ReingestionWebhookService.class);

    private final ApplicationEventPublisher eventPublisher;
    private final RestTemplate restTemplate;
    private final String webhookUrl;
    private final String webhookSecret;

    public ReingestionWebhookService(
            ApplicationEventPublisher eventPublisher,
            @Value("${app.n8n.reingestion-webhook-url:}") String webhookUrl,
            @Value("${app.n8n.webhook-secret:}") String webhookSecret
    ) {
        this.eventPublisher = eventPublisher;
        this.webhookUrl = webhookUrl;
        this.webhookSecret = webhookSecret;
        if (!webhookSecret.isBlank() && webhookSecret.getBytes(StandardCharsets.UTF_8).length < 32) {
            throw new IllegalArgumentException("N8N_WEBHOOK_SECRET must contain at least 32 private random bytes");
        }
        SimpleClientHttpRequestFactory requestFactory = new SimpleClientHttpRequestFactory();
        requestFactory.setConnectTimeout(Duration.ofSeconds(5));
        requestFactory.setReadTimeout(Duration.ofSeconds(15));
        this.restTemplate = new RestTemplate(requestFactory);
    }

    public void publishDecisionNoteCreated(DecisionNote note) {
        if (note == null || note.getTask() == null || note.getTask().getRequirement() == null
                || note.getTask().getRequirement().getProject() == null) {
            return;
        }
        Long projectId = note.getTask().getRequirement().getProject().getId();
        Map<String, Object> record = new LinkedHashMap<>();
        record.put("id", note.getId());
        record.put("project_id", projectId);
        record.put("task_id", note.getTask().getId());
        record.put("task_title", note.getTask().getTitle());
        record.put("what", note.getWhat());
        record.put("why", note.getWhy());
        record.put("author", note.getUser() != null ? note.getUser().getFullName() : "Unknown");
        record.put("created_at", note.getCreatedAt() != null ? note.getCreatedAt().toString() : null);

        ReingestionEventPayloadDTO payload = new ReingestionEventPayloadDTO(
                "DECISION_NOTE_CREATED",
                "DecisionNote",
                projectId,
                note.getId(),
                record
        );
        eventPublisher.publishEvent(new ReingestionEventReady(payload));
    }

    public void publishSprintClosed(Sprint sprint) {
        if (sprint == null || sprint.getProject() == null) {
            return;
        }
        Long projectId = sprint.getProject().getId();
        Map<String, Object> record = new LinkedHashMap<>();
        record.put("id", sprint.getSprintId());
        record.put("project_id", projectId);
        record.put("project_name", sprint.getProject().getName());
        record.put("objective", sprint.getObjective());
        record.put("start_date", sprint.getStartDate() != null ? sprint.getStartDate().toString() : null);
        record.put("end_date", sprint.getEndDate() != null ? sprint.getEndDate().toString() : null);
        record.put("planned_points", sprint.getPlannedPoints());
        record.put("sprint_status", sprint.getSprintStatus() != null ? sprint.getSprintStatus().name() : "DONE");
        record.put("created_at", sprint.getCreatedAt() != null ? sprint.getCreatedAt().toString() : null);

        ReingestionEventPayloadDTO payload = new ReingestionEventPayloadDTO(
                "SPRINT_CLOSED",
                "Sprint",
                projectId,
                sprint.getSprintId(),
                record
        );
        eventPublisher.publishEvent(new ReingestionEventReady(payload));
    }

    @Async
    @TransactionalEventListener(phase = TransactionPhase.AFTER_COMMIT, fallbackExecution = true)
    public void sendCommittedReingestion(ReingestionEventReady event) {
        if (webhookUrl == null || webhookUrl.isBlank() || webhookSecret == null || webhookSecret.isBlank()) {
            return;
        }
        try {
            HttpHeaders headers = new HttpHeaders();
            headers.setContentType(MediaType.APPLICATION_JSON);
            headers.set("X-LevelUP-Webhook-Token", webhookSecret);
            restTemplate.postForObject(webhookUrl, new HttpEntity<>(event.payload(), headers), String.class);
        } catch (Exception exception) {
            // Never log webhook URLs or fail business commits when optional re-ingestion automation is unreachable.
            log.warn("Re-ingestion webhook delivery failed for {} #{}: {}",
                    event.payload().sourceType(), event.payload().sourceId(), exception.getClass().getSimpleName());
        }
    }

    public record ReingestionEventReady(ReingestionEventPayloadDTO payload) {}
}
