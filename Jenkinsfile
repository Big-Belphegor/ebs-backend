pipeline {
    agent any

    parameters {
        string(name: 'IMAGE_TAG', defaultValue: 'latest', description: '后端镜像标签')
        string(name: 'COMPOSE_FILE', defaultValue: '../docker-compose.yml',
               description: 'docker-compose.yml 路径（相对当前 workspace）')
    }

    stages {
        stage('获取代码') {
            steps {
                checkout scm
            }
        }

        stage('编译') {
            steps {
                // Python 无需编译；用临时容器做语法编译检查，避免污染宿主机环境
                sh '''
                    docker run --rm \
                      -v "$PWD":/app \
                      -w /app \
                      python:3.13-slim \
                      python -m compileall -q app scripts
                '''
            }
        }

        stage('打镜像') {
            steps {
                sh "docker build -t ebs-backend:${params.IMAGE_TAG} ."
            }
        }

        stage('部署') {
            steps {
                sh """
                    export BACKEND_IMAGE_TAG=${params.IMAGE_TAG}
                    docker compose -f ${params.COMPOSE_FILE} up -d --force-recreate backend
                """
            }
        }
    }
}
