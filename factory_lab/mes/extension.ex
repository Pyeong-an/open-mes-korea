defmodule FactoryLab.Extension do
  @moduledoc "Order, maintenance and measurement routes in the local Factory Lab image."
  use OpenMes.Extension.Definition

  @impl true
  def id, do: :factory_lab
  @impl true
  def name, do: "Factory Lab"
  @impl true
  def description, do: "가상 조립 라인의 작업지시와 검사 실적, 정비 이력을 기록합니다."
  @impl true
  def category, do: :demo
  @impl true
  def version, do: "0.2.0"
  @impl true
  def enabled?, do: true

  @impl true
  def route_spec do
    %{
      scope: "/lab",
      pipeline: [:api, :require_device_token],
      routes: [
        {:post, "/measurements", FactoryLab.MeasurementController, :create},
        {:post, "/maintenance", FactoryLab.MaintenanceController, :create},
        {:get, "/maintenance/:run_id", FactoryLab.MaintenanceController, :show},
        {:post, "/orders", FactoryLab.OrderController, :create},
        {:get, "/orders/:run_id", FactoryLab.OrderController, :show},
        {:post, "/orders/:run_id/complete", FactoryLab.OrderController, :complete}
      ]
    }
  end
end
