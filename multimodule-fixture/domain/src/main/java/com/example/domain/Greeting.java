package com.example.domain;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.time.LocalDateTime;

/**
 * Greeting domain entity.
 *
 * Lombok annotations on this class are the primary test fixture for the
 * generated-method detector (FR-003):
 *   @Data           generates: getId, getMessage, getCreatedAt,
 *                              setId, setMessage, setCreatedAt,
 *                              equals, hashCode, toString
 *   @Builder        generates: static builder() method + Builder inner class
 *   @NoArgsConstructor  generates: Greeting()
 *   @AllArgsConstructor generates: Greeting(Long, String, LocalDateTime)
 *
 * All of the above must be marked is_generated=true and skipped during enrichment.
 */
@Data
@Entity
@Builder
@NoArgsConstructor
@AllArgsConstructor
@Table(name = "greetings")
public class Greeting {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private String message;

    @Column(name = "created_at")
    private LocalDateTime createdAt;
}
