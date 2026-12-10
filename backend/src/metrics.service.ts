import { Injectable } from '@nestjs/common';
import { Counter, Histogram, Registry, collectDefaultMetrics } from 'prom-client';

@Injectable()
export class MetricsService {
  readonly registry = new Registry();
  readonly simulations: Counter<'source'>;
  readonly cacheHits: Counter<'result'>;
  readonly recommendations: Counter<'outcome'>;
  readonly simulationSeconds: Histogram<'source'>;
  constructor() {
    collectDefaultMetrics({ register: this.registry, prefix: 'wifi_yahan_' });
    this.simulations = new Counter({ name: 'wifi_yahan_simulations_total', help: 'Wi-Fi coverage simulations requested', labelNames: ['source'], registers: [this.registry] });
    this.cacheHits = new Counter({ name: 'wifi_yahan_cache_lookups_total', help: 'Redis cache lookup results', labelNames: ['result'], registers: [this.registry] });
    this.recommendations = new Counter({ name: 'wifi_yahan_recommendations_total', help: 'Best router placement recommendations', labelNames: ['outcome'], registers: [this.registry] });
    this.simulationSeconds = new Histogram({ name: 'wifi_yahan_simulation_duration_seconds', help: 'Coverage calculation duration', labelNames: ['source'], buckets: [0.005,0.01,0.025,0.05,0.1,0.25,0.5,1], registers: [this.registry] });
  }
}
