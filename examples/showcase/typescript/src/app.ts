import express from "express";

import { health } from "./routes/health";

export const createApp = () => {
  const app = express();
  app.use("/health", health); // always on, for the load balancer
  return app;
};
