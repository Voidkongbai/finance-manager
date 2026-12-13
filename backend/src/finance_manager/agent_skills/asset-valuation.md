---
name: asset-valuation
title: 实物资产日均成本与折旧分析
description: 用于盘点个人实物资产（电子产品、器材、家具等）、分析持有天数、加权日均成本、登记最新二手估值与评估折旧。
---
# 实物资产日均成本与折旧分析 SOP

## 1. 数据核查
- 调用 `inspect_recurring_and_assets(domain="assets")` 获取用户全部实物资产（统一 CNY 币种）、分类汇总、持有天数、加权日均成本（`daily_weighted`）与最新估值折旧。
- 区分三种状态：`holding`（持有中，计入汇总）、`archived`（已归档/吃灰）、`disposed`（已出掉/报废）。

## 2. 分析维度
- **性价比/回本榜**：找出 `daily_cost` 最低（最值）与最高（购入不久或单价高）的持有物件。
- **贬值与残值**：对已有估值记录的物件展示「购入价 vs 最新估值 / 折旧率 / 日均折损」，对长期未更新估值的高价电子设备建议补录最新二手估值。
- **录入与状态变更**：支持通过 `manage_physical_asset` 新增物件、添加最新估值，或将出手的物件改为 `disposed` / `archived`。
